from django.conf import settings
from django.urls import reverse
from rest_framework import serializers

from .models import Role, User
from .rbac import can, capabilities_for


class UserSerializer(serializers.ModelSerializer):
    roles = serializers.SerializerMethodField()
    capabilities = serializers.SerializerMethodField()
    password_change_required = serializers.SerializerMethodField()
    debug_lab_url = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "email",
            "employee_id",
            "must_change_password",
            "password_change_required",
            "is_superuser",
            "roles",
            "capabilities",
            "debug_lab_url",
        ]

    def get_password_change_required(self, obj: User) -> bool:
        """Whether the app should *force* a change now: the account is flagged
        and enforcement is switched on (`ENFORCE_PASSWORD_CHANGE`)."""
        return bool(settings.ENFORCE_PASSWORD_CHANGE and obj.must_change_password)

    def get_debug_lab_url(self, obj: User) -> str:
        """The nav link into Debug Lab, if it's switched on here (empty when it isn't). It goes
        through this tool's launch endpoint, which signs the person in when Debug Lab is
        connected; people who see results land in its trainer view."""
        if not settings.DEBUG_LAB_URL:
            return ""
        path = reverse("debug_lab:launch")
        return f"{path}?as=trainer" if can(obj, "progress.view_results") else path

    def get_roles(self, obj: User) -> list[str]:
        return list(Role.objects.filter(assignments__user=obj).values_list("name", flat=True))

    def get_capabilities(self, obj: User) -> list[str]:
        return capabilities_for(obj)


class LoginSerializer(serializers.Serializer):
    # Accepts either username or email — resolved to the real username
    # before Django's own authenticate() is called (see views.LoginView).
    login = serializers.CharField()
    password = serializers.CharField(trim_whitespace=False)
