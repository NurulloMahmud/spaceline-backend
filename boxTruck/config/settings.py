from datetime import timedelta
from pathlib import Path
from decouple import config

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent


# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/5.0/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = config('SECRET_KEY')

LOCAL = config('LOCAL', default=False, cast=bool)

# SECURITY WARNING: don't run with debug turned on in production!
# Off unless asked for: a 500 under DEBUG sends the whole traceback to the browser.
DEBUG = config('DEBUG', default=LOCAL, cast=bool)

TEST_ENV = config('TEST_ENV', default=False, cast=bool)

ALLOWED_HOSTS = ["*"]


# Application definition

DJANGO_DEFAULT_APPS = [
    'jazzmin',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
]

THIRD_APPS = [
    'drf_yasg',
    'rest_framework',
    'rest_framework_simplejwt',
    'django_filters',
    'corsheaders',
    'anymail',
]

MY_APPS = [
    'users',
    'hiring',
    'billing',
    'payroll',
    'analytics',
    'ai',
    'mobile',
    'dispatchers',
    'charge',
    'accounting',
    'salaries',
    'hub',
    'devconsole',
    'dispatch_app',
]

INSTALLED_APPS = DJANGO_DEFAULT_APPS + THIRD_APPS + MY_APPS

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# Database
# https://docs.djangoproject.com/en/5.0/ref/settings/#databases

DB_NAME = None

if TEST_ENV:
    DB_NAME = config('TEST_DB_NAME')
else:
    DB_NAME = config('DB_NAME')

if LOCAL:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': DB_NAME,
            'USER': config('DB_USER'),
            'PASSWORD': config('DB_PASSWORD'),
            'HOST': config('DB_HOST'),
            'PORT': config('DB_PORT'),
        }
    }


# Password validation
# https://docs.djangoproject.com/en/5.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/5.0/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'America/Chicago'

USE_I18N = True

USE_TZ = True

AUTH_USER_MODEL = 'users.CustomUser'

# Default primary key field type
# https://docs.djangoproject.com/en/5.0/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

SWAGGER_SETTINGS = {
    'SECURITY_DEFINITIONS': {
        'Basic': {
            'type': 'basic'
        },
        'Bearer': {
            'type': 'apiKey',
            'name': 'Authorization',
            'in': 'header'
        }
    }
}

REST_FRAMEWORK = {
    # simplejwt's JWTAuthentication, unchanged for every token without a `dsid`
    # claim; BTM Dispatch phone tokens also need a live device (dispatch_app).
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'dispatch_app.authentication.DispatchJWTAuthentication',
    ),
    'DEFAULT_FILTER_BACKENDS': (
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.OrderingFilter',
        'rest_framework.filters.SearchFilter',
    ),
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(days=1),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=1),
    "ROTATE_REFRESH_TOKENS": False,
    "BLACKLIST_AFTER_ROTATION": False,
    "UPDATE_LAST_LOGIN": False,

    "ALGORITHM": "HS256",
    "SIGNING_KEY": SECRET_KEY,
    "VERIFYING_KEY": "",
    "AUDIENCE": None,
    "ISSUER": None,
    "JSON_ENCODER": None,
    "JWK_URL": None,
    "LEEWAY": 0,

    "AUTH_HEADER_TYPES": ("Bearer",),
    "AUTH_HEADER_NAME": "HTTP_AUTHORIZATION",
    "USER_ID_FIELD": "id",
    "USER_ID_CLAIM": "user_id",
    "USER_AUTHENTICATION_RULE": "rest_framework_simplejwt.authentication.default_user_authentication_rule",

    "AUTH_TOKEN_CLASSES": ("rest_framework_simplejwt.tokens.AccessToken",),
    "TOKEN_TYPE_CLAIM": "token_type",
    "TOKEN_USER_CLASS": "rest_framework_simplejwt.models.TokenUser",

    "JTI_CLAIM": "jti",

    "SLIDING_TOKEN_REFRESH_EXP_CLAIM": "refresh_exp",
    "SLIDING_TOKEN_LIFETIME": timedelta(minutes=5),
    "SLIDING_TOKEN_REFRESH_LIFETIME": timedelta(days=1),

    "TOKEN_OBTAIN_SERIALIZER": "rest_framework_simplejwt.serializers.TokenObtainPairSerializer",
    "TOKEN_REFRESH_SERIALIZER": "rest_framework_simplejwt.serializers.TokenRefreshSerializer",
    "TOKEN_VERIFY_SERIALIZER": "rest_framework_simplejwt.serializers.TokenVerifySerializer",
    "TOKEN_BLACKLIST_SERIALIZER": "rest_framework_simplejwt.serializers.TokenBlacklistSerializer",
    "SLIDING_TOKEN_OBTAIN_SERIALIZER": "rest_framework_simplejwt.serializers.TokenObtainSlidingSerializer",
    "SLIDING_TOKEN_REFRESH_SERIALIZER": "rest_framework_simplejwt.serializers.TokenRefreshSlidingSerializer",
}

JAZZMIN_SETTINGS = {
    "show_ui_builder": True,
    "theme": 'default',
    "site_title": "Box Truck Manage",
    "site_header": "Box Truck Manage",
    "welcome_sign": "Welcome to Box Truck Manage",
}

AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend',
]

CORS_ALLOW_ALL_ORIGINS = True
CORS_ALLOW_HEADERS = ['*']

DATA_UPLOAD_MAX_MEMORY_SIZE = 104857600

AWS_ACCESS_KEY_ID = config('AWS_ACCESS_KEY_ID')
AWS_SECRET_ACCESS_KEY = config('AWS_SECRET_ACCESS_KEY')
AWS_STORAGE_BUCKET_NAME = config('AWS_STORAGE_BUCKET_NAME')
AWS_S3_REGION_NAME = config('AWS_S3_REGION_NAME')
AWS_S3_SIGNATURE_NAME = config('AWS_S3_SIGNATURE_NAME')
AWS_S3_FILE_OVERWRITE = False
AWS_DEFAULT_ACL = None
# storage set up for media and static
AWS_S3_CUSTOM_DOMAIN = f'{AWS_STORAGE_BUCKET_NAME}.s3.{AWS_S3_REGION_NAME}.amazonaws.com'
AWS_S3_OBJECT_PARAMETERS = {
    'CacheControl': 'max-age=86400',  # 1 day cache
}

# Static files (CSS, JavaScript, Images)
STATIC_URL = f'https://{AWS_S3_CUSTOM_DOMAIN}/static/'

# Media files (Uploads). Production sets MEDIA_DOMAIN to our own server (nginx /files/ streams
# them from S3), which the office reaches far faster than S3 in Stockholm. Unset, links point at S3.
MEDIA_DOMAIN = config('MEDIA_DOMAIN', default=AWS_S3_CUSTOM_DOMAIN)
MEDIA_URL = f'https://{MEDIA_DOMAIN}/'

# Configure Django to use the custom storage backends
STORAGES = {
    "default": {
        "BACKEND": "storages.backends.s3boto3.S3Boto3Storage",
        "OPTIONS": {"custom_domain": MEDIA_DOMAIN},
    },
    "staticfiles": {
        "BACKEND": "storages.backends.s3boto3.S3StaticStorage",
    },
}

BOT_TOKEN = config('BOT_TOKEN')
RATE_CON_CHAT_ID = config('RATE_CON_CHAT_ID')
AI_ACCESS_TOKEN=config('AI_ACCESS_TOKEN')
CREATED_LOADS=config('CREATED_LOADS')
PC_MILER_URL=config('PC_MILER_URL')
PC_MILER_KEY=config('PC_MILER_KEY')
PC_MILER_ROUTE_PATH_URL=config('PC_MILER_ROUTE_PATH_URL')
PC_MILER_ROUTE_REPORTS_URL=config('PC_MILER_ROUTE_REPORTS_URL')
GEMINI_API_KEY=config('GEMINI_API_KEY')
GOOGLE_MAPS_API_KEY=config('GOOGLE_API_KEY')

# celery
CELERY_BROKER_URL = 'redis://localhost:6379/0'
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'

# email
EMAIL_BACKEND = 'anymail.backends.resend.EmailBackend'
ANYMAIL = {
    'RESEND_API_KEY': config('RESEND_API_KEY', default=''),
}

DEFAULT_FROM_EMAIL = config('DEFAULT_FROM_EMAIL', 'support@boxtruckmanage.com')

# assistant
INTERNAL_SERVICE_SECRET = config('INTERNAL_SERVICE_SECRET')
# The email agent on this server, for events the Django API puts on its stream
# (hiring/live.py). Empty turns the live hiring board off; boards then just refresh.
EMAIL_AGENT_INTERNAL_URL = config('EMAIL_AGENT_INTERNAL_URL', default='http://127.0.0.1:8100')

# atrek (Go loads/bids service) — for the handful of calls boxTruck makes
# outbound to it, e.g. telling its broker cache to refresh immediately
# after a broker is created/updated here, instead of it finding out on its
# own next 30s poll.
ATREK_BASE_URL = config('ATREK_BASE_URL', default='https://spaceline.boxtruckmanage.com/api/v1')

# Driver Hub (btm-driver-app): one shared driver app for every deployment.
# DRIVER_HUB_TOKEN is the service token the hub issued to this deployment; it
# is sent to the hub as a bearer token and expected back as X-Hub-Token.
DRIVER_HUB_URL = config('DRIVER_HUB_URL', default='https://drivers.boxtruckmanage.com')
DRIVER_HUB_TOKEN = config('DRIVER_HUB_TOKEN', default='')

# BTM Dispatch (dispatcher phone app, dispatch_app): the Redis the Go loads
# service and the email agent read `dispatch:dsid:<dsid>` from. Same server and
# database as Celery's broker and the loads service's REDIS_ADDR / REDIS_DB.
DISPATCH_REDIS_URL = config('DISPATCH_REDIS_URL', default='redis://localhost:6379/0')

# billing service (FastAPI + Stripe) — the `charge` app proxies the frontend's
# card / transaction / recurring calls to it, authenticated with our project API key.
BILLING_BASE_URL = config('BILLING_BASE_URL', default='https://billing.nahl-group.com/api')
BILLING_API_KEY = config('BILLING_API_KEY', default='')
# where Stripe returns the user after adding a card, when the frontend doesn't pass its own.
# /subscriptions is the page that polls the card setup status after the redirect.
BILLING_CARD_RETURN_URL = config(
    'BILLING_CARD_RETURN_URL',
    default=config('FRONTEND_URL', default='http://localhost:5173/').rstrip('/') + '/subscriptions',
)

# monthly usage bill: base fee + fee per load created that month (all statuses but Rejected),
# charged on CHARGE_DAY of the next month from CHARGE_HOUR (billing timezone), one card attempt
# a day for MAX_ATTEMPTS days. Months before START_PERIOD are never billed. Amounts in cents.
USAGE_BILLING_START_PERIOD = config('USAGE_BILLING_START_PERIOD', default='2026-11')
USAGE_BILLING_BASE_CENTS = config('USAGE_BILLING_BASE_CENTS', default=30000, cast=int)
USAGE_BILLING_PER_LOAD_CENTS = config('USAGE_BILLING_PER_LOAD_CENTS', default=100, cast=int)
USAGE_BILLING_CURRENCY = 'usd'
USAGE_BILLING_TZ = 'America/Chicago'
USAGE_BILLING_CHARGE_DAY = 3
USAGE_BILLING_CHARGE_HOUR = 6
USAGE_BILLING_MAX_ATTEMPTS = 4  # the 3rd, then a retry on each of the 4th, 5th and 6th


# Django's default logging writes to the console only while DEBUG is on, so with
# DEBUG off the request errors and their tracebacks would vanish from the
# supervisor log. Keep them on stderr either way.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        # Timestamps (UTC) let the Dev console place Django's own lines in time.
        'console': {'()': 'config.logfmt.UTCFormatter', 'fmt': '%(asctime)s %(levelname)s %(name)s: %(message)s'},
    },
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'formatter': 'console'},
    },
    'loggers': {
        'django': {'handlers': ['console'], 'level': 'INFO'},
        # Project loggers print once: propagate is off so the root logger adds nothing.
        # Hiring keeps its INFO lines (lead assignment, Telegram posts); the rest only warn.
        'hiring': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
        **{
            name: {'handlers': ['console'], 'level': 'WARNING', 'propagate': False}
            for name in (
                'users', 'billing', 'charge', 'accounting', 'hub',
                'devconsole', 'payroll', 'salaries', 'analytics', 'ai', 'mobile',
                'dispatchers', 'dispatch_app',
            )
        },
    },
}

# RTS Financial factoring: purchases go up over FTPS as one PDF per load plus a CSV listing them.
# The login is the RTS account number. Express stays off until RTS says how it is sent; giving it
# its own login here is one way, and turns the choice on in the Factoring Submission window.
RTS_HOST = config('RTS_HOST', default='ftps.rtsfinancial.com')
RTS_PORT = config('RTS_PORT', default=21, cast=int)
RTS_FTP_TLS = config('RTS_FTP_TLS', default=True, cast=bool)
RTS_ACCOUNTS = {
    'standard': {'login': config('SPACELINE_CLIENT', default=''), 'password': config('SPACELINE_PASSWORD', default='')},
    'express': {'login': config('RTS_EXPRESS_CLIENT', default=''), 'password': config('RTS_EXPRESS_PASSWORD', default='')},
}
