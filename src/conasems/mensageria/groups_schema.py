
GROUPS_SCHEMA = """

CREATE TABLE IF NOT EXISTS contact_groups (

    id INTEGER PRIMARY KEY AUTOINCREMENT,

    name TEXT NOT NULL COLLATE NOCASE UNIQUE,

    description TEXT,

    created_by TEXT NOT NULL,

    created_at TEXT NOT NULL,

    updated_at TEXT NOT NULL

);


CREATE TABLE IF NOT EXISTS contact_group_members (

    group_id INTEGER NOT NULL,

    contact_id INTEGER NOT NULL,

    added_by TEXT NOT NULL,

    created_at TEXT NOT NULL,

    PRIMARY KEY (group_id, contact_id),

    FOREIGN KEY (group_id)
        REFERENCES contact_groups(id)
        ON DELETE CASCADE,

    FOREIGN KEY (contact_id)
        REFERENCES contacts(id)
        ON DELETE CASCADE

);


CREATE INDEX IF NOT EXISTS
    idx_contact_group_members_contact

ON contact_group_members(contact_id);

"""

