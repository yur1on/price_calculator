from django.core.exceptions import PermissionDenied
from django.test import TestCase

from tenancy.test_react_orders import ReactRepairOrderTests
from tenancy.document_services import require_document_owner, require_document_printer
from tenancy.order_services import order_writable_by_member


class MasterOperationalPermissionsTests(ReactRepairOrderTests):
    def test_master_print_permission_does_not_grant_template_settings(self):
        require_document_printer(organization=self.organization, user=self.master, member=self.master_member)
        with self.assertRaises(PermissionDenied):
            require_document_owner(organization=self.organization, user=self.master, member=self.master_member)

    def test_master_can_write_workshop_order_assigned_to_another_performer(self):
        self.client.force_login(self.owner)
        order = self.create_order()
        order_writable_by_member(self.organization, self.master, self.master_member, order.pk)
