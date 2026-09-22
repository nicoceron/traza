"""Trusted role upgrades preserve revocation and cannot convert customer identities."""

from test_app_state import initialized_state, read

from cpdi_contracts import canonical_json_dumps


def test_internal_permission_upgrade_does_not_reactivate_or_convert_users(tmp_path):
    state = initialized_state(tmp_path)
    with state._database.connection() as db:
        db.execute(
            "UPDATE identity_principal SET permissions_json=? WHERE principal_id='report-callback'",
            (canonical_json_dumps(["internal:report_callback"]),),
        )
    state.register_internal_service("report-callback")
    with state.read(read()) as session:
        principal = session.principals.get_principal("report-callback")
        assert "internal:repeat_scheduler" in principal.permissions
    with state._database.connection() as db:
        db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='report-callback'")
    state.register_internal_service("report-callback")
    state.register_internal_service("admin-a")
    with state._database.connection() as db:
        assert (
            db.execute(
                "SELECT active FROM identity_principal WHERE principal_id='report-callback'"
            ).fetchone()[0]
            == 0
        )
        row = db.execute(
            "SELECT principal_type,tenant_id,roles_json FROM identity_principal "
            "WHERE principal_id='admin-a'"
        ).fetchone()
        assert row[0] == "user" and row[1] == "tenant-a"
        assert row[2] == canonical_json_dumps(["platform_admin"])
