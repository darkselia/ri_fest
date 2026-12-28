import secrets
from datetime import timedelta
from math import ceil
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from notifications.vk import profile_name_parts, vk_bot_ready

from .forms import VKRegistrationForm
from .models import PRIVACY_CONSENT_VERSION, User, VKAttempt, VKIdentity
from .rate_limits import rate_limit_response
from .services import (
    confirmed_vk_attempt,
    consume_vk_confirmation,
    send_verification_email,
    vk_confirmation,
)

REAUTH_DESTINATIONS = {
    "password": "accounts:profile",
    "email": "accounts:profile",
    "delete": "accounts:delete",
}


VK_PURPOSES = ("login", "link", *REAUTH_DESTINATIONS)


def _remaining_seconds(attempt):
    return max(0, ceil((attempt.expires_at - timezone.now()).total_seconds()))


def _attempt(request, *, lock=False):
    attempt_id = request.session.get("vk_attempt")
    if not attempt_id or request.GET.get("attempt") != str(attempt_id):
        return None
    attempts = VKAttempt.objects.select_for_update() if lock else VKAttempt.objects
    return attempts.filter(
        pk=attempt_id, session_key=request.session.session_key
    ).first()


@never_cache
@require_POST
def start(request):
    limited = rate_limit_response(request, "login")
    if limited is not None:
        return limited
    if not vk_bot_ready():
        return render(
            request,
            "accounts/auth/status.html",
            {
                "title": "Вход через ВКонтакте временно недоступен",
                "description": "Попробуйте снова через несколько минут.",
            },
            status=503,
        )
    purpose = request.POST.get("purpose", "login")
    if purpose not in VK_PURPOSES:
        raise Http404
    if purpose != "login" and not request.user.is_authenticated:
        raise PermissionDenied
    if purpose == "login" and request.user.is_authenticated:
        raise PermissionDenied
    if purpose in REAUTH_DESTINATIONS and (
        request.user.has_usable_password()
        or not VKIdentity.objects.filter(user=request.user).exists()
    ):
        raise PermissionDenied
    if not request.session.session_key:
        request.session.create()
    VKAttempt.objects.filter(
        session_key=request.session.session_key, consumed_at__isnull=True
    ).update(consumed_at=timezone.now())
    attempt = VKAttempt.objects.create(
        token=secrets.token_urlsafe(18),
        session_key=request.session.session_key,
        purpose=purpose,
        user=request.user if request.user.is_authenticated else None,
        expires_at=timezone.now() + timedelta(minutes=5),
        code=f"{secrets.randbelow(1000000):06d}",
    )
    request.session["vk_attempt"] = attempt.pk
    wait_url = reverse("accounts:vk_wait", query={"attempt": attempt.pk})
    return redirect(wait_url)


@never_cache
def wait(request):
    attempt = _attempt(request)
    if not attempt or not attempt.available:
        previous = request.GET.get("attempt", "")
        if (
            attempt is None
            and previous.isascii()
            and previous.isdigit()
            and len(previous) <= 18
        ):
            attempt = VKAttempt.objects.filter(
                pk=previous, session_key=request.session.session_key
            ).first()
        purpose = attempt.purpose if attempt else None
        if not request.user.is_authenticated:
            purpose = "login"
        elif purpose == "notification":
            purpose = "link"
        return render(
            request,
            "accounts/auth/vk_wait.html",
            {
                "title": "Подтверждение ВКонтакте",
                "expired": True,
                "attempt": attempt,
                "retry_purpose": purpose if purpose in VK_PURPOSES else None,
            },
        )
    url = f"https://vk.me/club{settings.VK_GROUP_ID}?" + urlencode(
        {"ref": attempt.token}
    )
    return render(
        request,
        "accounts/auth/vk_wait.html",
        {
            "title": "Подтверждение ВКонтакте",
            "attempt": attempt,
            "retry_purpose": attempt.purpose
            if attempt.purpose in VK_PURPOSES
            else None,
            "remaining_seconds": _remaining_seconds(attempt),
            "vk_url": url,
            "fallback": f"ВК-ВХОД {attempt.token}",
            "finish_url": reverse("accounts:vk_finish", query={"attempt": attempt.pk}),
            "status_url": reverse("accounts:vk_status", query={"attempt": attempt.pk}),
            "confirmed_message": {
                "login": "Подтверждение получено. Продолжаем вход…",
                "link": "Подтверждение получено. Подключаем ВКонтакте…",
                "password": "Подтверждение получено. Открываем форму установки пароля…",
                "email": "Подтверждение получено. Открываем форму смены почты…",
                "delete": "Подтверждение получено. Открываем форму удаления аккаунта…",
            }.get(attempt.purpose, "Подтверждение получено. Продолжаем…"),
        },
    )


@never_cache
def status(request):
    attempt = _attempt(request)
    if not attempt or not attempt.available:
        return JsonResponse({"status": "expired"})
    if attempt.confirmed_at:
        return JsonResponse({"status": "confirmed"})
    return JsonResponse(
        {"status": "waiting", "remaining_seconds": _remaining_seconds(attempt)}
    )


@never_cache
@require_POST
def finish(request):
    with transaction.atomic():
        attempt = _attempt(request, lock=True)
        if not attempt or not attempt.available or not attempt.confirmed_at:
            raise PermissionDenied
        if attempt.purpose != "login":
            if not request.user.is_authenticated or attempt.user_id != request.user.pk:
                raise PermissionDenied
            if attempt.purpose in ("link", "notification"):
                try:
                    with transaction.atomic():
                        identity, created = VKIdentity.objects.get_or_create(
                            user=request.user,
                            defaults={"vk_user_id": attempt.vk_user_id},
                        )
                        if not created and identity.vk_user_id != attempt.vk_user_id:
                            raise IntegrityError
                except IntegrityError:
                    messages.error(
                        request,
                        "Профиль ВКонтакте уже связан с другим аккаунтом или у вас уже есть привязка.",
                    )
                else:
                    messages.success(request, "ВКонтакте подключён.")
            elif attempt.purpose in REAUTH_DESTINATIONS:
                identity_id = (
                    VKIdentity.objects.filter(
                        user=request.user, vk_user_id=attempt.vk_user_id
                    )
                    .values_list("pk", flat=True)
                    .first()
                )
                if identity_id is None or request.user.has_usable_password():
                    raise PermissionDenied
                request.session[f"vk_confirmation_{attempt.purpose}"] = [
                    attempt.pk,
                    identity_id,
                ]
                return redirect(REAUTH_DESTINATIONS[attempt.purpose])
            else:
                raise PermissionDenied
            attempt.consumed_at = timezone.now()
            attempt.save(update_fields=["consumed_at"])
            if attempt.purpose == "notification":
                return redirect("notifications:preferences")
            return redirect("accounts:profile")
        identity = (
            VKIdentity.objects.select_related("user")
            .filter(vk_user_id=attempt.vk_user_id)
            .first()
        )
        if identity is None:
            return redirect(
                reverse("accounts:vk_register", query={"attempt": attempt.pk})
            )
        if not identity.user.is_active:
            raise PermissionDenied
        attempt.consumed_at = timezone.now()
        attempt.save(update_fields=["consumed_at"])
        login(request, identity.user)
    return redirect("accounts:home")


@never_cache
def register(request):
    attempt = _attempt(request)
    if (
        not attempt
        or not attempt.available
        or not attempt.confirmed_at
        or attempt.purpose != "login"
    ):
        raise PermissionDenied
    if request.method == "POST":
        limited = rate_limit_response(request, "register")
        if limited is not None:
            return limited
    form = VKRegistrationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        if User.objects.filter(email__iexact=email).exists():
            form.add_error(
                "email",
                "Этот адрес уже используется. Войдите в аккаунт и подключите ВКонтакте в личных данных.",
            )
        else:
            first_name, last_name = profile_name_parts(attempt.vk_user_id)
            try:
                with transaction.atomic():
                    attempt = _attempt(request, lock=True)
                    if (
                        not attempt
                        or not attempt.available
                        or not attempt.confirmed_at
                        or attempt.purpose != "login"
                    ):
                        raise PermissionDenied
                    user = User.objects.create_user(
                        email=email,
                        password=None,
                        first_name=first_name[:150],
                        last_name=last_name[:150],
                        privacy_consent_at=timezone.now(),
                        privacy_consent_version=PRIVACY_CONSENT_VERSION,
                    )
                    VKIdentity.objects.create(user=user, vk_user_id=attempt.vk_user_id)
                    attempt.consumed_at = timezone.now()
                    attempt.save(update_fields=["consumed_at"])
                login(request, user)
                if not send_verification_email(user, request):
                    messages.info(request, "Подтвердите почту позже в личных данных.")
                return redirect("accounts:home")
            except IntegrityError:
                form.add_error(
                    None,
                    "Аккаунт или профиль уже связан. Войдите и повторите подключение.",
                )
    return render(
        request,
        "accounts/auth/form.html",
        {
            "title": "Регистрация через ВКонтакте",
            "description": "Укажите почту. Подтвердить её можно позже.",
            "submit_label": "Завершить регистрацию",
            "form": form,
        },
    )


@require_POST
@login_required
def unlink(request):
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=request.user.pk)
        if not user.email_verified_at or not user.has_usable_password():
            messages.error(
                request,
                "Чтобы отключить ВКонтакте, подтвердите почту и установите пароль.",
            )
        else:
            VKIdentity.objects.filter(user=user).delete()
            messages.success(request, "Профиль ВКонтакте отвязан.")
    return redirect("accounts:profile")


@sensitive_post_parameters("new_password1", "new_password2")
@require_POST
@login_required
def set_password(request):
    from .forms import AccountSetPasswordForm
    from .views import profile_forms

    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=request.user.pk, is_active=True)
        confirmation = vk_confirmation(request, "password")
        if not confirmed_vk_attempt(user, "password", confirmation):
            raise PermissionDenied
        form = AccountSetPasswordForm(user, request.POST)
        if form.is_valid():
            consume_vk_confirmation(user, "password", confirmation)
            form.save()
            request.session.pop("vk_confirmation_password", None)
            update_session_auth_hash(request, user)
            messages.success(request, "Пароль установлен.")
            return redirect("accounts:profile")
    context = profile_forms(user, form, "password_form")
    context.update(
        title="Личные данные", account_tab="profile", vk_password_verified=True
    )
    return render(request, "accounts/settings/profile.html", context)
