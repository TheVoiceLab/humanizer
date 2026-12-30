"""Create the Drafts and DraftRevisions tables in Azure SQL. Safe to run more than once.

Run from app_server with the project's venv:
    .venv\\Scripts\\python.exe scripts\\create_draft_tables.py
It uses the same AZURE_SQL_* settings as the app (.env). It only adds tables, indexes and constraints.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import azure_sql  # noqa: E402

STATEMENTS = [
    """
    IF OBJECT_ID('dbo.Drafts', 'U') IS NULL
    CREATE TABLE dbo.Drafts (
        Id          uniqueidentifier NOT NULL CONSTRAINT PK_Drafts PRIMARY KEY,
        UserId      nvarchar(200)    NOT NULL,
        Title       nvarchar(120)    NOT NULL CONSTRAINT DF_Drafts_Title DEFAULT N'',
        DraftText   nvarchar(max)    NOT NULL CONSTRAINT DF_Drafts_Text DEFAULT N'',
        CreatedAt   datetime2(0)     NOT NULL,
        UpdatedAt   datetime2(0)     NOT NULL
    )
    """,
    """
    IF COL_LENGTH('dbo.Drafts', 'EvalUnique') IS NULL
    ALTER TABLE dbo.Drafts ADD
        EvalUnique      float          NULL,
        EvalRare        float          NULL,
        EvalClauses     float          NULL,
        EvalVariation   float          NULL,
        EvalAvgLen      float          NULL,
        EvalReadability float          NULL,
        EvalGenre       nvarchar(60)   NULL,
        EvalTone        nvarchar(60)   NULL,
        EvaluatedAt     datetime2(0)   NULL,
        EvalTextHash    char(64)       NULL
    """,
    """
    IF COL_LENGTH('dbo.Drafts', 'EvalCefr') IS NULL
    ALTER TABLE dbo.Drafts ADD EvalCefr varchar(2) NULL
    """,
    """
    IF COL_LENGTH('dbo.Drafts', 'EvalVoice') IS NULL
    ALTER TABLE dbo.Drafts ADD EvalVoice float NULL, EvalCoherence float NULL, EvalOriginality float NULL
    """,
    """
    IF COL_LENGTH('dbo.Drafts', 'EvalDescriptive') IS NULL
    ALTER TABLE dbo.Drafts ADD EvalDescriptive float NULL, EvalMechanics float NULL
    """,
    """
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_Drafts_User' AND object_id = OBJECT_ID('dbo.Drafts'))
    CREATE INDEX IX_Drafts_User ON dbo.Drafts (UserId, UpdatedAt DESC)
    """,
    """
    IF OBJECT_ID('dbo.DraftRevisions', 'U') IS NULL
    CREATE TABLE dbo.DraftRevisions (
        Seq          bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_DraftRevisions PRIMARY KEY,
        DraftId      uniqueidentifier    NOT NULL
                     CONSTRAINT FK_DraftRevisions_Drafts REFERENCES dbo.Drafts (Id) ON DELETE CASCADE,
        Label        nvarchar(200)       NOT NULL,
        RevisionText nvarchar(max)       NOT NULL,
        WordCount    int                 NOT NULL,
        CreatedAt    datetime2(0)        NOT NULL
    )
    """,
    """
    IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_DraftRevisions_Draft' AND object_id = OBJECT_ID('dbo.DraftRevisions'))
    CREATE INDEX IX_DraftRevisions_Draft ON dbo.DraftRevisions (DraftId, Seq)
    """,
]


def main() -> None:
    conn = azure_sql.connect()
    try:
        cur = conn.cursor()
        for sql in STATEMENTS:
            cur.execute(sql)
        conn.commit()
        cur.execute(
            "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
            "WHERE TABLE_NAME IN ('Drafts', 'DraftRevisions') ORDER BY TABLE_NAME"
        )
        names = [row[0] for row in cur.fetchall()]
        print("Tables present:", ", ".join(names))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
