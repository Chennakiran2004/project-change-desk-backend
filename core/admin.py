from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Alert, Change, Comparison, Decision, DocumentVersion, Organisation, Project, User


@admin.register(User)
class TenantUserAdmin(UserAdmin):
    list_display = ("username", "organisation", "role", "is_staff")
    list_filter = ("organisation", "role")
    fieldsets = UserAdmin.fieldsets + (("Organisation", {"fields": ("organisation", "role")}),)


admin.site.register([Organisation, Project, DocumentVersion, Comparison, Change, Decision, Alert])
