from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.pool import StaticPool
import os

# Override with e.g. sqlite:///:memory: for pytest (see tests/conftest.py).
SQLALCHEMY_DATABASE_URL = os.getenv("ZASHPAL_SQLITE_URL", "sqlite:///./zashpal_ops.db")

_connect_args = {"check_same_thread": False, "timeout": 15}
_engine_kw: dict = {}
if ":memory:" in SQLALCHEMY_DATABASE_URL:
    _engine_kw["poolclass"] = StaticPool

# Added timeout=15 to prevent "database is locked" errors during concurrent submissions
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args=_connect_args,
    **_engine_kw,
)

# Enable WAL mode for high-performance concurrent reads/writes
@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA foreign_keys=ON") # Enforce relational integrity
    cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def bump_staff_task_serial(connection) -> int:
    """
    Next monotonic Task ID (1, 2, 3, …). Single row table staff_task_serial_seq is updated in-place
    so concurrent flushes cannot reuse the same number.
    """
    connection.execute(text("UPDATE staff_task_serial_seq SET seq = seq + 1 WHERE id = 1"))
    row = connection.execute(text("SELECT seq FROM staff_task_serial_seq WHERE id = 1")).fetchone()
    if not row or row[0] is None:
        raise RuntimeError("staff_task_serial_seq missing; restart the application once.")
    return int(row[0])


def run_safe_migrations():
    """
    Lightweight SQLite-safe schema patching for additive columns.
    This keeps old local DB files compatible without requiring Alembic.
    """
    with engine.begin() as conn:
        user_columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(users)").fetchall()
        }
        if "login_id" not in user_columns:
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN login_id VARCHAR")
        if "manager_id" not in user_columns:
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN manager_id INTEGER")
        if "permissions_override_json" not in user_columns:
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN permissions_override_json TEXT DEFAULT '{}'"
            )
        if "enable_browser_access" not in user_columns:
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN enable_browser_access BOOLEAN DEFAULT 1"
            )
        if "enable_pwa_access" not in user_columns:
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN enable_pwa_access BOOLEAN DEFAULT 1"
            )
        if "enable_mobile_app_access" not in user_columns:
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN enable_mobile_app_access BOOLEAN DEFAULT 1"
            )
        if "enable_mobile_browser_access" not in user_columns:
            conn.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN enable_mobile_browser_access BOOLEAN DEFAULT 1"
            )
        conn.exec_driver_sql(
            """
            UPDATE users
            SET
                enable_browser_access = COALESCE(enable_browser_access, 1),
                enable_pwa_access = COALESCE(enable_pwa_access, 1),
                enable_mobile_app_access = COALESCE(enable_mobile_app_access, 1),
                enable_mobile_browser_access = COALESCE(enable_mobile_browser_access, 1)
            """
        )
        conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_login_id ON users (login_id)")
        conn.exec_driver_sql(
            """
            UPDATE users
            SET login_id = 'EMP' || printf('%04d', id)
            WHERE login_id IS NULL OR TRIM(login_id) = ''
            """
        )

        assignment_columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(checklist_assignments)").fetchall()
        }
        if "frequency" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN frequency VARCHAR")
        if "assigned_by_id" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN assigned_by_id INTEGER")
        if "assignment_mode" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN assignment_mode VARCHAR")
        if "assigned_designation" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN assigned_designation VARCHAR")
        if "active_from" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN active_from DATETIME")
        if "expires_at" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN expires_at DATETIME")
        if "schedule_end_mode" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN schedule_end_mode VARCHAR")
        if "scheduled_end_date" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN scheduled_end_date DATE")
        if "active_time" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN active_time VARCHAR")
        if "expires_time" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN expires_time VARCHAR")
        if "frequency_interval_days" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN frequency_interval_days INTEGER")
        if "frequency_weekday" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN frequency_weekday INTEGER")
        if "frequency_month_day" not in assignment_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN frequency_month_day INTEGER")
        if "prior_assignee_name" not in assignment_columns:
            conn.exec_driver_sql(
                "ALTER TABLE checklist_assignments ADD COLUMN prior_assignee_name VARCHAR"
            )
        if "is_archived" not in assignment_columns:
            conn.exec_driver_sql(
                "ALTER TABLE checklist_assignments ADD COLUMN is_archived BOOLEAN DEFAULT 0"
            )
        _assign_cols_final = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(checklist_assignments)").fetchall()
        }
        if "is_archived" in _assign_cols_final:
            conn.exec_driver_sql(
                "UPDATE checklist_assignments SET is_archived = 0 WHERE is_archived IS NULL"
            )
        if "is_on_hold" not in _assign_cols_final:
            conn.exec_driver_sql(
                "ALTER TABLE checklist_assignments ADD COLUMN is_on_hold BOOLEAN DEFAULT 0"
            )
        _assign_cols_hold = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(checklist_assignments)").fetchall()
        }
        if "is_on_hold" in _assign_cols_hold:
            conn.exec_driver_sql(
                "UPDATE checklist_assignments SET is_on_hold = 0 WHERE is_on_hold IS NULL"
            )
        _assign_cols_created = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(checklist_assignments)").fetchall()
        }
        if "created_at" not in _assign_cols_created:
            conn.exec_driver_sql("ALTER TABLE checklist_assignments ADD COLUMN created_at DATETIME")
            conn.exec_driver_sql(
                """
                UPDATE checklist_assignments
                SET created_at = datetime(scheduled_date || ' 12:00:00')
                WHERE created_at IS NULL AND scheduled_date IS NOT NULL
                """
            )
            conn.exec_driver_sql(
                "UPDATE checklist_assignments SET created_at = datetime('now') WHERE created_at IS NULL"
            )
        conn.exec_driver_sql(
            """
            UPDATE checklist_assignments
            SET assignment_mode = CASE
                WHEN assignment_mode IS NULL OR TRIM(assignment_mode) = '' THEN
                    CASE
                        WHEN assigned_to_id IS NULL THEN 'staff_wise'
                        ELSE 'staff_wise'
                    END
                ELSE assignment_mode
            END
            """
        )

        question_columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(checklist_questions)").fetchall()
        }
        if "checklist_title" not in question_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_questions ADD COLUMN checklist_title VARCHAR")
        if "checklist_details" not in question_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_questions ADD COLUMN checklist_details TEXT")
        if "supporting_document_path" not in question_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_questions ADD COLUMN supporting_document_path VARCHAR")
        if "supporting_document_formats_json" not in question_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_questions ADD COLUMN supporting_document_formats_json TEXT")
        if "response_options_json" not in question_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_questions ADD COLUMN response_options_json TEXT")

        # ------------------------------------------------------------
        # ChecklistTemplate: group_code (UI "Checklist Code" grouping)
        # ------------------------------------------------------------
        template_columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(checklist_templates)").fetchall()
        }
        if "group_code" not in template_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_templates ADD COLUMN group_code VARCHAR")
        conn.exec_driver_sql(
            """
            UPDATE checklist_templates
            SET group_code = template_code
            WHERE group_code IS NULL OR TRIM(group_code) = ''
            """
        )
        if "depends_on_order_num" not in question_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_questions ADD COLUMN depends_on_order_num INTEGER")
        if "depends_on_choice" not in question_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_questions ADD COLUMN depends_on_choice VARCHAR")
        if "depends_on_mode" not in question_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_questions ADD COLUMN depends_on_mode VARCHAR")
        if "section_name" not in question_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_questions ADD COLUMN section_name VARCHAR")
        if "section_page" not in question_columns:
            conn.exec_driver_sql("ALTER TABLE checklist_questions ADD COLUMN section_page INTEGER")

        # ------------------------------------------------------------
        # Designation/User Role permission flags
        # ------------------------------------------------------------
        designation_columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(designations)").fetchall()
        }
        if "is_admin" not in designation_columns:
            conn.exec_driver_sql("ALTER TABLE designations ADD COLUMN is_admin BOOLEAN DEFAULT 0")
        if "is_super_admin" not in designation_columns:
            conn.exec_driver_sql("ALTER TABLE designations ADD COLUMN is_super_admin BOOLEAN DEFAULT 0")

        # Page/action permissions
        permission_columns = [
            "can_view_dashboard",
            "can_view_execution",
            "can_execute_checklists",
            "can_assign_checklists",
            "can_view_reports",
            "can_export_reports",
            "can_view_sops",
            "can_view_capa",
            "can_manage_checklist_designations",
            "can_manage_checklist_departments",
            "can_manage_checklist_clusters",
            "can_manage_checklist_templates",
            "can_manage_store_master",
            "can_manage_staff_master",
            "can_manage_employee_hierarchy",
            "can_manage_user_roles",
            "can_view_admin_logs",
            "can_manage_admin_settings",
            "can_manage_database_tools",
        ]
        for col in permission_columns:
            if col not in designation_columns:
                conn.exec_driver_sql(f"ALTER TABLE designations ADD COLUMN {col} BOOLEAN DEFAULT 0")
        if "permissions_json" not in designation_columns:
            conn.exec_driver_sql("ALTER TABLE designations ADD COLUMN permissions_json TEXT DEFAULT '{}'")

        # Ensure existing default role names have correct access flags.
        conn.exec_driver_sql(
            """
            UPDATE designations
            SET is_super_admin = 1,
                is_admin = 1
            WHERE TRIM(name) = 'Super Admin'
            """
        )
        conn.exec_driver_sql(
            """
            UPDATE designations
            SET is_admin = 1
            WHERE TRIM(name) IN ('Brand Head', 'Cluster Manager')
            """
        )

        # Default permissions for known roles (can be overridden later via UI).
        conn.exec_driver_sql(
            """
            UPDATE designations
            SET
                can_view_dashboard = 1,
                can_view_execution = 1,
                can_execute_checklists = 1,
                can_assign_checklists = 1,
                can_view_reports = 1,
                can_export_reports = 1,
                can_view_sops = 1,
                can_view_capa = 1,
                can_manage_checklist_designations = 1,
                can_manage_checklist_departments = 1,
                can_manage_checklist_clusters = 1,
                can_manage_checklist_templates = 1,
                can_manage_store_master = 1,
                can_manage_staff_master = 1,
                can_manage_employee_hierarchy = 1,
                can_manage_user_roles = 1,
                can_view_admin_logs = 1,
                can_manage_admin_settings = 1,
                can_manage_database_tools = 1
            WHERE TRIM(name) = 'Super Admin'
            """
        )

        conn.exec_driver_sql(
            """
            UPDATE designations
            SET
                can_view_dashboard = 1,
                can_view_execution = 1,
                can_execute_checklists = 1,
                can_assign_checklists = 1,
                can_view_reports = 1,
                can_export_reports = 1,
                can_view_sops = 1,
                can_view_capa = 1,
                can_manage_checklist_designations = 1,
                can_manage_checklist_departments = 1,
                can_manage_checklist_clusters = 1,
                can_manage_checklist_templates = 1,
                can_manage_store_master = 1,
                can_manage_staff_master = 1,
                can_manage_employee_hierarchy = 1,
                can_manage_user_roles = 1,
                can_view_admin_logs = 1,
                can_manage_admin_settings = 1,
                can_manage_database_tools = 1
            WHERE TRIM(name) IN ('Brand Head', 'Cluster Manager')
            """
        )

        conn.exec_driver_sql(
            """
            UPDATE designations
            SET
                can_view_dashboard = 1,
                can_view_execution = 1,
                can_execute_checklists = 1,
                can_assign_checklists = 0,
                can_view_reports = 1,
                can_export_reports = 0,
                can_view_sops = 1,
                can_view_capa = 0
            WHERE TRIM(name) IN ('Store Manager', 'Associate')
            """
        )

        # Operational tasks created by reporting managers for their staff (Create Task page).
        staff_tasks_table = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='staff_tasks'"
        ).fetchone()
        if not staff_tasks_table:
            conn.exec_driver_sql(
                """
                CREATE TABLE staff_tasks (
                    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                    task_code VARCHAR(16),
                    title VARCHAR(500) NOT NULL,
                    details TEXT,
                    assigned_to_id INTEGER NOT NULL REFERENCES users(id),
                    assigned_by_id INTEGER NOT NULL REFERENCES users(id),
                    due_date DATE,
                    priority VARCHAR(16) NOT NULL DEFAULT 'Medium',
                    extended_due_date DATE,
                    status VARCHAR(32) NOT NULL DEFAULT 'Pending',
                    score REAL NOT NULL DEFAULT 0,
                    submitted_at DATETIME,
                    completion_remarks TEXT,
                    resolution_choice VARCHAR(32),
                    created_at DATETIME,
                    updated_at DATETIME
                )
                """
            )
            conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_staff_tasks_assigned_to ON staff_tasks (assigned_to_id)"
            )
            conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_staff_tasks_assigned_by ON staff_tasks (assigned_by_id)"
            )

        staff_tasks_exists = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='staff_tasks'"
        ).fetchone()
        if staff_tasks_exists:
            st_cols = {
                row[1] for row in conn.exec_driver_sql("PRAGMA table_info(staff_tasks)").fetchall()
            }
            if "score" not in st_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE staff_tasks ADD COLUMN score REAL NOT NULL DEFAULT 0"
                )
            if "submitted_at" not in st_cols:
                conn.exec_driver_sql("ALTER TABLE staff_tasks ADD COLUMN submitted_at DATETIME")
            if "completion_remarks" not in st_cols:
                conn.exec_driver_sql("ALTER TABLE staff_tasks ADD COLUMN completion_remarks TEXT")
            if "resolution_choice" not in st_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE staff_tasks ADD COLUMN resolution_choice VARCHAR(32)"
                )
            if "reassignment_history" not in st_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE staff_tasks ADD COLUMN reassignment_history TEXT"
                )
            if "task_code" not in st_cols:
                conn.exec_driver_sql("ALTER TABLE staff_tasks ADD COLUMN task_code VARCHAR(16)")
            if "extended_due_date" not in st_cols:
                conn.exec_driver_sql("ALTER TABLE staff_tasks ADD COLUMN extended_due_date DATE")
            if "priority" not in st_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE staff_tasks ADD COLUMN priority VARCHAR(16) NOT NULL DEFAULT 'Medium'"
                )
            conn.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_staff_tasks_task_code ON staff_tasks (task_code)"
            )
            conn.exec_driver_sql(
                """
                UPDATE staff_tasks
                SET status = 'Submitted', score = 100, submitted_at = COALESCE(submitted_at, updated_at, created_at)
                WHERE TRIM(COALESCE(status, '')) = 'Done'
                """
            )

            # Keep staff_task_serial_seq at least as high as max numeric task_code (1, 2, 3, …).
            if "task_code" in st_cols:
                seq_tbl = conn.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='staff_task_serial_seq'"
                ).fetchone()
                if not seq_tbl:
                    conn.exec_driver_sql(
                        """
                        CREATE TABLE staff_task_serial_seq (
                            id INTEGER NOT NULL PRIMARY KEY CHECK (id = 1),
                            seq INTEGER NOT NULL DEFAULT 0
                        )
                        """
                    )
                conn.exec_driver_sql(
                    "INSERT OR IGNORE INTO staff_task_serial_seq (id, seq) VALUES (1, 0)"
                )
                max_n = 0
                for (tc,) in conn.execute(
                    text(
                        "SELECT task_code FROM staff_tasks "
                        "WHERE task_code IS NOT NULL AND TRIM(COALESCE(task_code, '')) != ''"
                    )
                ).fetchall():
                    s = str(tc).strip() if tc is not None else ""
                    if s.isdigit():
                        max_n = max(max_n, int(s))
                cur_row = conn.execute(
                    text("SELECT seq FROM staff_task_serial_seq WHERE id = 1")
                ).fetchone()
                cur = int(cur_row[0]) if cur_row and cur_row[0] is not None else 0
                if max_n > cur:
                    conn.execute(
                        text("UPDATE staff_task_serial_seq SET seq = :m WHERE id = 1"),
                        {"m": max_n},
                    )

        # Monotonic Task ID counter table (when staff_tasks did not exist yet this run).
        seq_tbl_outer = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='staff_task_serial_seq'"
        ).fetchone()
        if not seq_tbl_outer:
            conn.exec_driver_sql(
                """
                CREATE TABLE staff_task_serial_seq (
                    id INTEGER NOT NULL PRIMARY KEY CHECK (id = 1),
                    seq INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.exec_driver_sql(
                "INSERT OR IGNORE INTO staff_task_serial_seq (id, seq) VALUES (1, 0)"
            )

        staff_task_att_table = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='staff_task_attachments'"
        ).fetchone()
        if not staff_task_att_table:
            conn.exec_driver_sql(
                """
                CREATE TABLE staff_task_attachments (
                    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                    staff_task_id INTEGER NOT NULL REFERENCES staff_tasks(id) ON DELETE CASCADE,
                    file_path VARCHAR(512) NOT NULL,
                    original_filename VARCHAR(255),
                    attachment_kind VARCHAR(16) NOT NULL DEFAULT 'creator',
                    created_at DATETIME
                )
                """
            )
            conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_staff_task_attachments_task_id "
                "ON staff_task_attachments (staff_task_id)"
            )

        sta_exists = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='staff_task_attachments'"
        ).fetchone()
        if sta_exists:
            sta_cols = {
                row[1] for row in conn.exec_driver_sql("PRAGMA table_info(staff_task_attachments)").fetchall()
            }
            if "attachment_kind" not in sta_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE staff_task_attachments ADD COLUMN attachment_kind VARCHAR(16) DEFAULT 'creator'"
                )
                conn.exec_driver_sql(
                    "UPDATE staff_task_attachments SET attachment_kind = 'creator' "
                    "WHERE attachment_kind IS NULL OR TRIM(COALESCE(attachment_kind, '')) = ''"
                )

        # Notification Control (global settings)
        notif_tbl = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='notification_control'"
        ).fetchone()
        if not notif_tbl:
            conn.exec_driver_sql(
                """
                CREATE TABLE notification_control (
                    id INTEGER NOT NULL PRIMARY KEY,
                    rule_name VARCHAR(100) NOT NULL DEFAULT 'Default',
                    is_active BOOLEAN NOT NULL DEFAULT 1,
                    enable_web BOOLEAN NOT NULL DEFAULT 1,
                    enable_mobile BOOLEAN NOT NULL DEFAULT 1,
                    enable_browser BOOLEAN NOT NULL DEFAULT 1,
                    enable_pwa BOOLEAN NOT NULL DEFAULT 1,
                    enable_mobile_browser BOOLEAN NOT NULL DEFAULT 1,
                    enable_mobile_app BOOLEAN NOT NULL DEFAULT 1,
                    notify_on_checklist BOOLEAN NOT NULL DEFAULT 1,
                    notify_on_task BOOLEAN NOT NULL DEFAULT 1,
                    notify_on_assignment BOOLEAN NOT NULL DEFAULT 1,
                    notify_on_recurring BOOLEAN NOT NULL DEFAULT 1,
                    rule_event VARCHAR(40) NOT NULL DEFAULT 'checklist_assignment',
                    notify_on_create BOOLEAN NOT NULL DEFAULT 1,
                    reminder_offsets_csv VARCHAR(250) NOT NULL DEFAULT '',
                    max_per_event INTEGER NOT NULL DEFAULT 1,
                    cooldown_minutes INTEGER NOT NULL DEFAULT 0,
                    quiet_hours_start VARCHAR(5) NOT NULL DEFAULT '',
                    quiet_hours_end VARCHAR(5) NOT NULL DEFAULT '',
                    target_roles_csv VARCHAR(500) NOT NULL DEFAULT '',
                    updated_at DATETIME
                )
                """
            )
            conn.exec_driver_sql("INSERT OR IGNORE INTO notification_control (id) VALUES (1)")
        else:
            notif_cols = {
                row[1] for row in conn.exec_driver_sql("PRAGMA table_info(notification_control)").fetchall()
            }
            if "rule_name" not in notif_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE notification_control ADD COLUMN rule_name VARCHAR(100) DEFAULT 'Default'"
                )
            if "notify_on_checklist" not in notif_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE notification_control ADD COLUMN notify_on_checklist BOOLEAN DEFAULT 1"
                )
            if "notify_on_task" not in notif_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE notification_control ADD COLUMN notify_on_task BOOLEAN DEFAULT 1"
                )
            if "rule_event" not in notif_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE notification_control ADD COLUMN rule_event VARCHAR(40) DEFAULT 'checklist_assignment'"
                )
            if "reminder_offsets_csv" not in notif_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE notification_control ADD COLUMN reminder_offsets_csv VARCHAR(250) DEFAULT ''"
                )
            if "target_roles_csv" not in notif_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE notification_control ADD COLUMN target_roles_csv VARCHAR(500) DEFAULT ''"
                )
            if "notify_on_create" not in notif_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE notification_control ADD COLUMN notify_on_create BOOLEAN DEFAULT 1"
                )
            if "enable_browser" not in notif_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE notification_control ADD COLUMN enable_browser BOOLEAN DEFAULT 1"
                )
                conn.exec_driver_sql(
                    "ALTER TABLE notification_control ADD COLUMN enable_pwa BOOLEAN DEFAULT 1"
                )
                conn.exec_driver_sql(
                    "ALTER TABLE notification_control ADD COLUMN enable_mobile_browser BOOLEAN DEFAULT 1"
                )
                conn.exec_driver_sql(
                    "ALTER TABLE notification_control ADD COLUMN enable_mobile_app BOOLEAN DEFAULT 1"
                )
                conn.exec_driver_sql(
                    """
                    UPDATE notification_control
                    SET enable_browser = COALESCE(enable_web, 1),
                        enable_pwa = COALESCE(enable_web, 1),
                        enable_mobile_browser = COALESCE(enable_mobile, 1),
                        enable_mobile_app = COALESCE(enable_mobile, 1)
                    """
                )
            # Seed new checklist flag from old assignment flag if present.
            if "notify_on_assignment" in notif_cols:
                conn.exec_driver_sql(
                    """
                    UPDATE notification_control
                    SET notify_on_checklist = COALESCE(notify_on_assignment, 1)
                    WHERE notify_on_checklist IS NULL
                    """
                )
            conn.exec_driver_sql("INSERT OR IGNORE INTO notification_control (id) VALUES (1)")

        # notify_user() matches task assignment pushes only to rows with rule_event=task_assignment.
        # Legacy DBs often had a single checklist_assignment rule — Create Task alerts never fired.
        notif_seed_chk = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='notification_control'"
        ).fetchone()
        if notif_seed_chk:
            tr = conn.exec_driver_sql(
                "SELECT COUNT(*) FROM notification_control WHERE rule_event = 'task_assignment'"
            ).fetchone()
            if tr and int(tr[0] or 0) == 0:
                mx = conn.exec_driver_sql("SELECT COALESCE(MAX(id), 0) FROM notification_control").fetchone()
                new_id = int(mx[0] or 0) + 1
                conn.execute(
                    text(
                        """
                        INSERT INTO notification_control (
                            id, rule_name, is_active, enable_web, enable_mobile,
                            enable_browser, enable_pwa, enable_mobile_browser, enable_mobile_app,
                            notify_on_checklist, notify_on_task, notify_on_assignment, notify_on_recurring,
                            rule_event, notify_on_create, reminder_offsets_csv, max_per_event, cooldown_minutes,
                            quiet_hours_start, quiet_hours_end, target_roles_csv, updated_at
                        ) VALUES (
                            :id, 'Default tasks', 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 'task_assignment', 1, '', 1, 0, '', '', '', datetime('now')
                        )
                        """
                    ),
                    {"id": new_id},
                )

        wpush_tbl = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='web_push_subscriptions'"
        ).fetchone()
        if wpush_tbl:
            wpush_cols = {
                row[1] for row in conn.exec_driver_sql("PRAGMA table_info(web_push_subscriptions)").fetchall()
            }
            if "client_surface" not in wpush_cols:
                conn.exec_driver_sql(
                    "ALTER TABLE web_push_subscriptions ADD COLUMN client_surface VARCHAR(24) DEFAULT NULL"
                )

        dispatch_tbl = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='notification_dispatch_logs'"
        ).fetchone()
        if not dispatch_tbl:
            conn.exec_driver_sql(
                """
                CREATE TABLE notification_dispatch_logs (
                    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                    rule_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    event_key VARCHAR(120) NOT NULL,
                    offset_minutes INTEGER NOT NULL DEFAULT 0,
                    sent_at DATETIME
                )
                """
            )
            conn.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_notification_dispatch_once "
                "ON notification_dispatch_logs (rule_id, user_id, event_key, offset_minutes)"
            )

    _backfill_weekly_frequency_weekday()
    _backfill_monthly_frequency_month_day()
    _backfill_staff_task_codes()


def backfill_staff_task_codes() -> None:
    """Assign serial task_code to staff_tasks rows that are missing it (safe to call on each request)."""
    _backfill_staff_task_codes()


def _backfill_weekly_frequency_weekday():
    """Legacy Weekly rows: set frequency_weekday from scheduled_date when missing."""
    import datetime

    with engine.begin() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, scheduled_date
                FROM checklist_assignments
                WHERE TRIM(COALESCE(frequency, '')) = 'Weekly'
                  AND frequency_weekday IS NULL
                """
            )
        ).fetchall()
        for rid, sd in rows:
            if sd is None:
                wd = datetime.date.today().weekday()
            elif isinstance(sd, str):
                wd = datetime.date.fromisoformat(sd[:10]).weekday()
            else:
                wd = sd.weekday()
            conn.execute(
                text("UPDATE checklist_assignments SET frequency_weekday = :wd WHERE id = :id"),
                {"wd": wd, "id": rid},
            )


def _backfill_staff_task_codes():
    """Assign next serial task_code to any staff_tasks row missing it (uses staff_task_serial_seq)."""
    with engine.begin() as conn:
        exists = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='staff_tasks'"
        ).fetchone()
        if not exists:
            return
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(staff_tasks)").fetchall()}
        if "task_code" not in cols:
            return
        seq_exists = conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='staff_task_serial_seq'"
        ).fetchone()
        if not seq_exists:
            return

        missing = conn.execute(
            text(
                "SELECT id FROM staff_tasks "
                "WHERE task_code IS NULL OR TRIM(COALESCE(task_code, '')) = '' "
                "ORDER BY id ASC"
            )
        ).fetchall()
        for (tid,) in missing:
            code = str(bump_staff_task_serial(conn))
            conn.execute(
                text("UPDATE staff_tasks SET task_code = :c WHERE id = :id"),
                {"c": code, "id": tid},
            )


def _backfill_monthly_frequency_month_day():
    """Legacy Monthly rows: set frequency_month_day from scheduled_date.day when missing."""
    import datetime

    with engine.begin() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, scheduled_date
                FROM checklist_assignments
                WHERE TRIM(COALESCE(frequency, '')) = 'Monthly'
                  AND frequency_month_day IS NULL
                """
            )
        ).fetchall()
        for rid, sd in rows:
            if sd is None:
                dom = datetime.date.today().day
            elif isinstance(sd, str):
                dom = datetime.date.fromisoformat(sd[:10]).day
            else:
                dom = sd.day
            conn.execute(
                text("UPDATE checklist_assignments SET frequency_month_day = :dom WHERE id = :id"),
                {"dom": dom, "id": rid},
            )
