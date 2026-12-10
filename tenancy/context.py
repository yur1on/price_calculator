"""Request-bound organization identity; no session or global role fallback."""

from dataclasses import dataclass

from .models import FinancialPermissionGrant, Organization, OrganizationMember
from .services import has_financial_permission


@dataclass(frozen=True)
class TenantContext:
    organization: Organization
    member: OrganizationMember

    @property
    def role(self):
        return self.member.role

    def has_financial_permission(self, code):
        if code not in FinancialPermissionGrant.Code.values:
            return False
        return has_financial_permission(member=self.member, code=code)

    @property
    def can_view_finance(self):
        return self.role == OrganizationMember.Role.OWNER or (
            self.role == OrganizationMember.Role.ADMIN and
            self.has_financial_permission(FinancialPermissionGrant.Code.VIEW_FINANCE)
        )

    @property
    def can_view_payroll(self):
        return self.role == OrganizationMember.Role.OWNER or (
            self.role == OrganizationMember.Role.ADMIN and
            self.has_financial_permission(FinancialPermissionGrant.Code.VIEW_ALL_PAYROLL)
        )

    @property
    def can_manage_income_expense(self):
        return self.role == OrganizationMember.Role.OWNER or (
            self.role == OrganizationMember.Role.ADMIN and
            self.has_financial_permission(FinancialPermissionGrant.Code.MANAGE_INCOME_EXPENSE)
        )

    @property
    def can_manage_purchasing(self):
        return self.role == OrganizationMember.Role.OWNER or (
            self.role == OrganizationMember.Role.ADMIN and
            self.has_financial_permission(FinancialPermissionGrant.Code.MANAGE_PURCHASING)
        )

    @property
    def can_manage_settings(self):
        return self.role == OrganizationMember.Role.OWNER or (
            self.role == OrganizationMember.Role.ADMIN and
            self.has_financial_permission(FinancialPermissionGrant.Code.MANAGE_WORKSHOP_SETTINGS)
        )
