from django import forms
from django.contrib import admin
from django.contrib.auth import logout
from django.contrib.auth.admin import GroupAdmin as DjangoGroupAdmin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.html import format_html, format_html_join
from django.utils.text import capfirst
from django.views.decorators.debug import sensitive_post_parameters
from unfold.admin import ModelAdmin
from unfold.forms import AdminPasswordChangeForm
from unfold.widgets import UnfoldAdminPasswordWidget

from .forms import AccountChangeForm, AccountCreationForm, AccountDeletionForm
from .models import User
from .rate_limits import rate_limit_response
from .services import AccountDeletionConflict, delete_account

admin.site.unregister(Group)


def organizer_permissions(team):
    scope = Q()
    allowed = {
        "festivals": {
            "festival": ("add", "view", "change", "delete", "publish", "restore")
        },
        "applications": {
            "application": ("add", "view", "change"),
            "formfield": ("add", "view", "change", "delete"),
            "formoption": ("add", "view", "change", "delete"),
            "serviceoption": ("add", "view", "change", "delete"),
        },
    }
    if team and team.is_site:
        allowed["content"] = {
            "page": ("add", "view", "change", "delete"),
            "contentfile": ("add", "view", "change", "delete"),
            "sitesettings": ("view", "change"),
        }
    for app, models in allowed.items():
        for model, actions in models.items():
            scope |= Q(
                content_type__app_label=app,
                content_type__model=model,
                codename__in=[f"{action}_{model}" for action in actions],
            )
    return Permission.objects.filter(scope)


def organizer_permission_label(permission):
    model = permission.content_type.model_class()
    action = {
        "add": "добавление",
        "view": "просмотр",
        "change": "редактирование",
        "delete": "удаление",
        "publish": "публикация",
        "restore": "возврат из архива",
    }.get(permission.codename.partition("_")[0])
    if model and action:
        return f"{capfirst(model._meta.verbose_name_plural)} — {action}"
    return str(permission)


class OrganizerGroupForm(forms.ModelForm):
    class Meta:
        model = Group
        fields = ("name", "permissions")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        permissions = self.fields["permissions"]
        permissions.queryset = permissions.queryset.select_related("content_type")
        permissions.label_from_instance = organizer_permission_label
        permissions.label = "Возможности группы"
        permissions.help_text = (
            "Выберите права, которые получат участники группы. "
            "Права из других групп и личные разрешения пользователя продолжают действовать."
        )
        if not self.instance.pk and not self.is_bound:
            self.initial.setdefault("permissions", organizer_permissions(None))

    def clean_name(self):
        from festivals.models import OrganizerTeam

        name = self.cleaned_data["name"]
        flag = {"Тестовая": "is_test", "Организаторы РИ-фест": "is_site"}.get(name)
        if (
            flag
            and OrganizerTeam.objects.filter(**{flag: True})
            .exclude(group_id=self.instance.pk)
            .exists()
        ):
            raise ValidationError("Эта специальная команда уже существует.")
        return name


@admin.register(Group)
class GroupAdmin(DjangoGroupAdmin, ModelAdmin):
    form = OrganizerGroupForm
    change_form_template = "admin/accounts/group_change_form.html"

    readonly_fields = ("members",)

    def get_fields(self, request, obj=None):
        return ("name", "members", "permissions") if obj else ("name", "permissions")

    @admin.display(description="Участники группы")
    def members(self, obj):
        members = obj.user_set.order_by("email").only(
            "email", "first_name", "last_name"
        )
        links = format_html_join(
            "",
            '<li><a class="underline" href="{}">{}</a></li>',
            (
                (
                    reverse("admin:accounts_user_change", args=[member.pk]),
                    f"{member.get_full_name()} ({member.email})"
                    if member.get_full_name()
                    else member.email,
                )
                for member in members
            ),
        )
        if not links:
            return "В группе пока нет участников."
        return format_html('<ul class="space-y-1 break-all">{}</ul>', links)

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

    def save_model(self, request, obj, form, change):
        from festivals.models import OrganizerTeam

        super().save_model(request, obj, form, change)
        if not change:
            OrganizerTeam.objects.create(
                group=obj,
                is_test=obj.name == "Тестовая",
                is_site=obj.name == "Организаторы РИ-фест",
            )


@admin.register(User)
class UserAdmin(DjangoUserAdmin, ModelAdmin):
    search_help_text = "Поиск по email, имени и фамилии"
    list_filter_sheet = False
    change_form_template = "admin/accounts/change_form.html"
    add_form = AccountCreationForm
    form = AccountChangeForm
    change_password_form = AdminPasswordChangeForm
    ordering = ("email",)
    list_display = (
        "email",
        "first_name",
        "last_name",
        "is_staff",
        "staff_groups",
        "is_active",
    )
    search_fields = ("email", "first_name", "last_name")
    list_filter = ("is_active", "is_staff", "is_superuser", "groups")
    readonly_fields = (
        "last_login",
        "date_joined",
        "email_verification_pending",
        "email_verified_at",
        "pending_email",
        "privacy_consent_status",
        "privacy_consent_at",
        "privacy_consent_version",
    )
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Личные данные", {"fields": ("first_name", "last_name")}),
        (
            "Доступ",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                ),
            },
        ),
        (
            "Подтверждение email",
            {
                "fields": (
                    "email_verification_pending",
                    "email_verified_at",
                    "pending_email",
                )
            },
        ),
        (
            "Согласие на обработку персональных данных",
            {
                "fields": (
                    "privacy_consent_status",
                    "privacy_consent_at",
                    "privacy_consent_version",
                )
            },
        ),
        ("Даты", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {"fields": ("email", "usable_password", "password1", "password2")},
        ),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("groups")

    @admin.display(description="Статус согласия")
    def privacy_consent_status(self, obj):
        return "Принято" if obj.privacy_consent_at else "Не зафиксировано"

    @admin.display(description="Группы")
    def staff_groups(self, obj):
        if obj.is_staff:
            return ", ".join(sorted(group.name for group in obj.groups.all())) or "—"
        return "—"

    def get_changelist_instance(self, request):
        changelist = super().get_changelist_instance(request)
        for spec in changelist.filter_specs:
            spec.title = capfirst(spec.title)
        return changelist

    def save_model(self, request, obj, form, change):
        if change and not obj.is_active:
            # Saving an account as disabled is an explicit administrative block.
            obj.email_verification_pending = False
        if change and (not obj.is_active or "email" in form.changed_data):
            obj.pending_email = ""
            obj.email_change_id = None
        if change and "email" in form.changed_data:
            obj.email_verified_at = None
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        user = form.instance
        if (
            not user.is_staff
            and user.groups.filter(organizer_team__isnull=False).exists()
        ):
            user.is_staff = True
            user.save(update_fields=["is_staff"])

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return False

    def render_change_form(
        self, request, context, add=False, change=False, form_url="", obj=None
    ):
        context["can_delete_account"] = (
            obj is not None
            and request.user.is_superuser
            and request.user.has_perm("accounts.delete_user")
        )
        return super().render_change_form(request, context, add, change, form_url, obj)

    def get_urls(self):
        return [
            path(
                "<int:object_id>/delete-account/",
                self.admin_site.admin_view(self.delete_account_view),
                name="accounts_user_delete_account",
            )
        ] + super().get_urls()

    @method_decorator(sensitive_post_parameters("current_password"))
    def delete_account_view(self, request, object_id):
        if not request.user.is_superuser or not request.user.has_perm(
            "accounts.delete_user"
        ):
            raise PermissionDenied
        target = get_object_or_404(User, pk=object_id)
        form = AccountDeletionForm(
            request.POST if request.method == "POST" else None, user=request.user
        )
        form.fields["current_password"].widget = UnfoldAdminPasswordWidget()
        status = 200
        if request.method == "POST":
            limited = rate_limit_response(request, "login", email=request.user.email)
            if limited is not None:
                return limited
            if form.is_valid():
                try:
                    delete_account(
                        object_id,
                        actor=request.user,
                        password=form.cleaned_data["current_password"],
                    )
                except ValidationError as error:
                    form.add_error(None, error)
                    status = 409 if isinstance(error, AccountDeletionConflict) else 200
                else:
                    if object_id == request.user.pk:
                        logout(request)
                        self.message_user(request, "Аккаунт удалён.")
                        return redirect("accounts:login")
                    self.message_user(
                        request, "Аккаунт удалён. Обезличенная история сохранена."
                    )
                    return redirect("admin:accounts_user_changelist")
        return TemplateResponse(
            request,
            "admin/festivals/confirm_action.html",
            {
                **self.admin_site.each_context(request),
                "title": "Удалить аккаунт",
                "description": (
                    "Аккаунт будет удалён без возможности восстановления. Все черновики будут удалены навсегда. Отправленные анкеты будут отозваны и обезличены. Для подтверждения введите свой пароль администратора."
                ),
                "confirm_label": "Удалить аккаунт",
                "danger": True,
                "form": form,
                "opts": self.model._meta,
                "original": target,
                "cancel_url": reverse("admin:accounts_user_change", args=[object_id]),
            },
            status=status,
        )
