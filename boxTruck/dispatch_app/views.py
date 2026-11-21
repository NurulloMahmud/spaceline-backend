"""BTM Dispatch endpoints (SPEC-1.0 sections 4 to 6).

Web (normal JWT): link-code/, device/.
Dev console (developers): dev/users/, dev/link-code/, dev/device/.
Hub (X-Hub-Token): devices/, session/, devices/revoke/.
Email agent (X-Internal-Secret): internal/notify/.
Errors are {"error": ..., "code": ...} like the hub's own.
"""

import logging
import uuid
from typing import Any

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import status, views
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from hub.permissions import IsHubService
from hub.services import driver_hub
from users.permissions import IsDeveloper, IsInternalService

from . import services, state
from .mailbox import mailbox_for
from .models import DispatchDevice

logger = logging.getLogger(__name__)


def error(http_status: int, code: str, message: str) -> Response:
    return Response({"error": message, "code": code}, status=http_status)


def _body(request: Request) -> dict[str, Any]:
    return request.data if isinstance(request.data, dict) else {}


def _int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


# --- Web --------------------------------------------------------------------


def phone_token_refused(request: Request) -> Response | None:
    """A phone's own token may not make link codes or unlink: only the web may."""
    token = getattr(request, "auth", None)
    if token is not None and hasattr(token, "get") and token.get(services.DSID_CLAIM) is not None:
        return error(
            status.HTTP_403_FORBIDDEN,
            "phone_token",
            "Do this on the BTM website, not from the app.",
        )
    return None


class LinkCodeView(views.APIView):
    """POST /api/dispatch-app/link-code/: a 2 minute code for the signed-in user to scan in the app.

    DELETE: the dialog closed; the hub kills the user's unused codes (background).
    """

    permission_classes = [IsAuthenticated]

    def delete(self, request: Request) -> Response:
        refused = phone_token_refused(request)
        if refused:
            return refused
        services.cancel_codes_on_hub(request.user.id)
        return Response({"ok": True})

    def post(self, request: Request) -> Response:
        refused = phone_token_refused(request)
        if refused:
            return refused
        # The user's own link always gets the link email, even right after a
        # developer made a test code for them.
        state.clear_quiet_link(request.user.id)
        return link_code_reply(request.user, "Your account is turned off.")


def link_code_reply(user: Any, inactive_message: str) -> Response:
    """Ask the hub for a 2 minute code for `user`: 201 {code, qr_text, expires_at, created_at}."""
    # Django's clock, so the web compares it with linked_at from the same clock.
    created_at = timezone.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    if not driver_hub.configured():
        return error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "hub_not_configured",
            "BTM Dispatch is not set up for this company.",
        )
    try:
        reply = driver_hub.dispatch_link_code(
            btm_user_id=user.id,
            first_name=user.first_name,
            last_name=user.last_name,
            email=user.email,
            active=user.is_active,
        )
    except driver_hub.DriverHubError as exc:
        if exc.status_code == 409 and exc.code == "user_inactive":
            return error(status.HTTP_409_CONFLICT, "user_inactive", inactive_message)
        logger.warning("dispatch link code for user %s failed: %s", user.id, exc)
        return error(
            status.HTTP_502_BAD_GATEWAY,
            "hub_unreachable",
            "Could not reach BTM Dispatch. Try again.",
        )
    reply = reply if isinstance(reply, dict) else {}
    return Response(
        {
            "code": reply.get("code"),
            "qr_text": reply.get("qr_text"),
            "expires_at": reply.get("expires_at"),
            "created_at": created_at,
        },
        status=status.HTTP_201_CREATED,
    )


def device_dict(device: DispatchDevice | None) -> dict[str, Any] | None:
    if device is None:
        return None
    return {
        "platform": device.platform,
        "device_label": device.device_label,
        "linked_at": device.created_at,
        "last_seen_at": device.last_seen_at,
    }


class DeviceView(views.APIView):
    """GET /api/dispatch-app/device/: the linked phone, or null. DELETE: unlink it."""

    permission_classes = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        refused = phone_token_refused(request)
        if refused:
            return refused
        device = DispatchDevice.objects.filter(
            user=request.user, revoked_at__isnull=True
        ).first()
        return Response({"device": device_dict(device)})

    def delete(self, request: Request) -> Response:
        refused = phone_token_refused(request)
        if refused:
            return refused
        user_id = request.user.id
        services.revoke_user(user_id, DispatchDevice.UNLINKED)
        # Also when nothing was live here: it clears a workspace the hub still shows.
        # In the background: the phone is cut off already, and its next session
        # call drops the workspace even if the hub misses this.
        services.unlink_on_hub(user_id)
        return Response({"ok": True})


# --- Dev console ------------------------------------------------------------------
#
# A developer links the app as any user to test it: the same hub code as the
# user's own Profile card, but no link email goes to the user (state.mark_quiet_link).


class DevView(views.APIView):
    permission_classes = [IsDeveloper]

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        super().initial(request, *args, **kwargs)
        self.refused = phone_token_refused(request)

    def target(self, request: Request) -> Any:
        """The user named by user_id in the body or the query string, or None."""
        user_id = _int(_body(request).get("user_id") or request.query_params.get("user_id"))
        if user_id is None:
            return None
        return get_user_model().objects.filter(pk=user_id).first()


def no_user() -> Response:
    return error(status.HTTP_404_NOT_FOUND, "user_not_found", "No such user.")


class DevUsersView(DevView):
    """GET /api/dispatch-app/dev/users/: every user with the phone linked to them.

    {hub: bool, users: [{id, username, first_name, last_name, email, department,
    is_active, device: null | {platform, device_label, linked_at, last_seen_at}}]}
    """

    def get(self, request: Request) -> Response:
        if self.refused:
            return self.refused
        users = (
            get_user_model()
            .objects.select_related("department")
            .order_by("-is_active", "first_name", "last_name", "username")
        )
        devices = {
            d.user_id: d
            for d in DispatchDevice.objects.filter(revoked_at__isnull=True, user__isnull=False)
        }
        rows = [
            {
                "id": u.id,
                "username": u.username,
                "first_name": u.first_name,
                "last_name": u.last_name,
                "email": u.email,
                "department": u.department.name if u.department else None,
                "is_active": u.is_active,
                "device": device_dict(devices.get(u.id)),
            }
            for u in users
        ]
        return Response({"hub": driver_hub.configured(), "users": rows})


class DevLinkCodeView(DevView):
    """POST /api/dispatch-app/dev/link-code/ {user_id}: a code to link the app as that user.

    DELETE ?user_id=: the dialog closed; the user's unused codes die.
    """

    def post(self, request: Request) -> Response:
        if self.refused:
            return self.refused
        user = self.target(request)
        if user is None:
            return no_user()
        state.mark_quiet_link(user.id, request.user.id)
        logger.info("dispatch: user %s made a Dev console link code for user %s", request.user.id, user.id)
        reply = link_code_reply(user, "This user is turned off.")
        if reply.status_code != status.HTTP_201_CREATED:
            state.clear_quiet_link(user.id)
        return reply

    def delete(self, request: Request) -> Response:
        if self.refused:
            return self.refused
        user = self.target(request)
        if user is None:
            return no_user()
        services.cancel_codes_on_hub(user.id)
        state.clear_quiet_link(user.id)
        return Response({"ok": True})


class DevDeviceView(DevView):
    """GET /api/dispatch-app/dev/device/?user_id=: that user's linked phone, or null.

    DELETE ?user_id=: unlink it, like the user's own Unlink.
    """

    def get(self, request: Request) -> Response:
        if self.refused:
            return self.refused
        user = self.target(request)
        if user is None:
            return no_user()
        device = DispatchDevice.objects.filter(user=user, revoked_at__isnull=True).first()
        return Response({"device": device_dict(device)})

    def delete(self, request: Request) -> Response:
        if self.refused:
            return self.refused
        user = self.target(request)
        if user is None:
            return no_user()
        services.revoke_user(user.id, DispatchDevice.UNLINKED)
        services.unlink_on_hub(user.id)
        logger.info("dispatch: user %s unlinked user %s from the Dev console", request.user.id, user.id)
        return Response({"ok": True})


# --- Hub ----------------------------------------------------------------------


class HubView(views.APIView):
    authentication_classes: list = []
    permission_classes = [IsHubService]


class DevicesView(HubView):
    """POST /api/dispatch-app/devices/: the hub links a phone; the user's other devices are revoked."""

    def post(self, request: Request) -> Response:
        data = _body(request)
        user_id = _int(data.get("btm_user_id"))
        if user_id is None:
            return error(status.HTTP_404_NOT_FOUND, "user_not_found", "No such user.")
        try:
            device, token = services.create_device(
                user_id,
                data.get("hub_workspace_id"),
                data.get("platform"),
                data.get("device_label"),
            )
        except services.UserNotFound:
            return error(status.HTTP_404_NOT_FOUND, "user_not_found", "No such user.")
        except services.UserInactive:
            return error(status.HTTP_409_CONFLICT, "user_inactive", "This user is turned off.")
        return Response(
            {
                "device_id": str(device.id),
                "device_token": token,
                "user": services.user_dict(device.user),
                "mailbox": mailbox_for(device.user_id),
            },
            status=status.HTTP_201_CREATED,
        )


class SessionView(HubView):
    """POST /api/dispatch-app/session/: device token -> 10 minute access token."""

    def post(self, request: Request) -> Response:
        device = services.live_device_for(_body(request).get("device_token"))
        if device is None:
            return error(
                status.HTTP_401_UNAUTHORIZED, "device_revoked", "This phone is no longer linked."
            )
        try:
            reply = services.exchange_session(device)
        except services.DeviceRevoked:
            return error(
                status.HTTP_401_UNAUTHORIZED, "device_revoked", "This phone is no longer linked."
            )
        reply["mailbox"] = mailbox_for(device.user_id)
        return Response(reply)


class RevokeView(HubView):
    """POST /api/dispatch-app/devices/revoke/ {device_id} or {device_token}.

    200 {revoked: bool}, also when already revoked or unknown.
    """

    def post(self, request: Request) -> Response:
        data = _body(request)
        devices = None
        device_id = data.get("device_id")
        token = data.get("device_token")
        if device_id:
            try:
                devices = DispatchDevice.objects.filter(pk=uuid.UUID(str(device_id)))
            except (TypeError, ValueError):
                devices = None
        elif token and isinstance(token, str):
            devices = DispatchDevice.objects.filter(token_hash=services.hash_token(token))
        revoked = services.revoke(devices, DispatchDevice.HUB) if devices is not None else []
        return Response({"revoked": bool(revoked)})


# --- Email agent -----------------------------------------------------------------


class InternalNotifyView(views.APIView):
    """POST /api/dispatch-app/internal/notify/: the email agent's broker_reply, bid_won, bid_booked.

    Body {btm_user_id, kind, title, body, data}. Answers at once; the hub is
    called after, in the background. {"queued": false} when skipped (nobody
    linked, user inactive, hub not configured).
    """

    authentication_classes: list = []
    permission_classes = [IsInternalService]

    def post(self, request: Request) -> Response:
        data = _body(request)
        user_id = _int(data.get("btm_user_id"))
        kind = str(data.get("kind") or "")
        if user_id is None or kind not in services.NOTIFY_KINDS:
            return error(
                status.HTTP_400_BAD_REQUEST,
                "bad_request",
                f"btm_user_id and kind ({', '.join(services.NOTIFY_KINDS)}) are required",
            )
        extra = data.get("data") if isinstance(data.get("data"), dict) else {}
        queued = services.notify(user_id, kind, data.get("title"), data.get("body"), extra)
        return Response({"queued": queued})
