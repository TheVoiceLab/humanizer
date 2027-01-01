"""Drafts, their revisions and their last evaluation, stored in Azure SQL (dbo.Drafts, dbo.DraftRevisions).

A draft keeps at most MAX_REVISIONS revisions. A save that adds revisions also deletes the oldest
ones in the same transaction, so the count never goes above the limit.

The evaluation (the draft characteristics from the Foundry model) is stored on the draft row. EvalTextHash
is the SHA-256 of the text that was evaluated, so a later load can tell whether the text has changed.

Driver: mssql-python, qmark placeholders (`?` with a tuple). Same conventions as reconstructor_store.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

from . import azure_sql
from .azure_sql import StorageError  # noqa: F401  (re-exported for the routes)

MAX_REVISIONS = 10

_SCHEMA = """
IF OBJECT_ID('dbo.Drafts', 'U') IS NULL
CREATE TABLE dbo.Drafts (
    Id          uniqueidentifier NOT NULL CONSTRAINT PK_Drafts PRIMARY KEY,
    UserId      nvarchar(200)    NOT NULL,
    Title       nvarchar(120)    NOT NULL CONSTRAINT DF_Drafts_Title DEFAULT N'',
    DraftText   nvarchar(max)    NOT NULL CONSTRAINT DF_Drafts_Text DEFAULT N'',
    CreatedAt   datetime2(0)     NOT NULL,
    UpdatedAt   datetime2(0)     NOT NULL
);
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
    EvalTextHash    char(64)       NULL;
IF COL_LENGTH('dbo.Drafts', 'EvalCefr') IS NULL
ALTER TABLE dbo.Drafts ADD EvalCefr varchar(2) NULL;
IF COL_LENGTH('dbo.Drafts', 'EvalVoice') IS NULL
ALTER TABLE dbo.Drafts ADD EvalVoice float NULL, EvalCoherence float NULL, EvalOriginality float NULL;
IF COL_LENGTH('dbo.Drafts', 'EvalDescriptive') IS NULL
ALTER TABLE dbo.Drafts ADD EvalDescriptive float NULL, EvalMechanics float NULL;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_Drafts_User' AND object_id = OBJECT_ID('dbo.Drafts'))
CREATE INDEX IX_Drafts_User ON dbo.Drafts (UserId, UpdatedAt DESC);
IF OBJECT_ID('dbo.DraftRevisions', 'U') IS NULL
CREATE TABLE dbo.DraftRevisions (
    Seq          bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_DraftRevisions PRIMARY KEY,
    DraftId      uniqueidentifier    NOT NULL
                 CONSTRAINT FK_DraftRevisions_Drafts REFERENCES dbo.Drafts (Id) ON DELETE CASCADE,
    Label        nvarchar(200)       NOT NULL,
    RevisionText nvarchar(max)       NOT NULL,
    WordCount    int                 NOT NULL,
    CreatedAt    datetime2(0)        NOT NULL
);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_DraftRevisions_Draft' AND object_id = OBJECT_ID('dbo.DraftRevisions'))
CREATE INDEX IX_DraftRevisions_Draft ON dbo.DraftRevisions (DraftId, Seq);
"""

_EVAL_COLS = ("EvalUnique, EvalRare, EvalClauses, EvalVariation, EvalAvgLen, EvalReadability, "
              "EvalGenre, EvalTone, EvaluatedAt, EvalTextHash, EvalCefr, "
              "EvalVoice, EvalCoherence, EvalOriginality, EvalDescriptive, EvalMechanics")


class DraftNotFound(Exception):
    """No draft with this id belongs to the user."""


def _run(work):
    azure_sql.ensure_schema("Drafts", _SCHEMA)
    return azure_sql.run(work)


def valid_draft_id(value: str) -> str | None:
    try:
        return str(uuid.UUID(value)).lower()
    except (ValueError, TypeError, AttributeError):
        return None


def _to_dt(ms: int) -> datetime:
    """Browser milliseconds -> naive UTC datetime for datetime2."""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).replace(tzinfo=None)


def _to_ms(dt: datetime) -> int:
    return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _evaluation(eval_row, text: str) -> dict | None:
    """The stored evaluation, or None. `stale` is True when the draft text changed after it was evaluated."""
    if not eval_row or eval_row[8] is None:  # EvaluatedAt
        return None
    (unique, rare, clauses, variation, avg_len, readability, genre, tone,
     evaluated_at, text_hash, cefr, voice, coherence, originality, descriptive, mechanics) = eval_row
    return {
        "unique": unique, "rare": rare, "clauses": clauses, "variation": variation,
        "genre": genre, "tone": tone, "cefr": cefr,
        "voice": voice, "coherence": coherence, "originality": originality,
        "descriptive": descriptive, "mechanics": mechanics,
        "evaluatedAt": _to_ms(evaluated_at),
        "stale": text_hash != _text_hash(text),
    }


def _draft_dict(draft_id: str, title: str, text: str, updated: datetime, revisions: list, eval_row) -> dict:
    return {
        "id": draft_id, "title": title, "text": text, "updated": _to_ms(updated),
        "revisions": revisions, "evaluation": _evaluation(eval_row, text),
    }


def _revisions(cur, draft_id: str) -> list[dict]:
    cur.execute(
        "SELECT Seq, Label, RevisionText, WordCount, CreatedAt FROM ("
        "  SELECT TOP (?) Seq, Label, RevisionText, WordCount, CreatedAt FROM dbo.DraftRevisions"
        "  WHERE DraftId = ? ORDER BY Seq DESC) AS newest ORDER BY Seq ASC",
        (MAX_REVISIONS, draft_id),
    )
    return [
        {"id": seq, "label": label, "text": rtext, "words": words, "at": _to_ms(created)}
        for seq, label, rtext, words, created in cur.fetchall()
    ]


def _read_one(cur, draft_id: str) -> dict:
    cur.execute(f"SELECT Title, DraftText, UpdatedAt, {_EVAL_COLS} FROM dbo.Drafts WHERE Id = ?", (draft_id,))
    row = cur.fetchone()
    return _draft_dict(draft_id, row[0], row[1], row[2], _revisions(cur, draft_id), row[3:])


def list_drafts(user_id: str) -> list[dict]:
    """The user's drafts, newest first, each with its newest revisions (oldest first) and last evaluation."""
    def work(cur):
        cur.execute(f"SELECT Id, Title, DraftText, UpdatedAt, {_EVAL_COLS} FROM dbo.Drafts "
                    "WHERE UserId = ? ORDER BY UpdatedAt DESC", (user_id,))
        rows = cur.fetchall()
        return [_draft_dict(str(r[0]).lower(), r[1], r[2], r[3], _revisions(cur, str(r[0]).lower()), r[4:])
                for r in rows]
    return _run(work)


def draft_exists(user_id: str, draft_id: str) -> bool:
    def work(cur):
        cur.execute("SELECT 1 FROM dbo.Drafts WHERE Id = ? AND UserId = ?", (draft_id, user_id))
        return cur.fetchone() is not None
    return _run(work)


def save_evaluation(user_id: str, draft_id: str, text: str, evaluation: dict) -> dict:
    """Store the evaluation on the draft row. Evaluation belongs to the draft, not to a revision.
    EvalTextHash is the hash of the text that was evaluated; Save never changes these columns."""
    def work(cur):
        cur.execute("SELECT UserId FROM dbo.Drafts WITH (UPDLOCK, HOLDLOCK) WHERE Id = ?", (draft_id,))
        row = cur.fetchone()
        if row is None or row[0] != user_id:
            raise DraftNotFound(draft_id)
        cur.execute("UPDATE dbo.Drafts SET EvalUnique = ?, EvalRare = ?, EvalClauses = ?, EvalVariation = ?, "
                    "EvalAvgLen = ?, EvalReadability = ?, EvalGenre = ?, EvalTone = ?, EvaluatedAt = ?, "
                    "EvalTextHash = ?, EvalCefr = ?, EvalVoice = ?, EvalCoherence = ?, EvalOriginality = ?, "
                    "EvalDescriptive = ?, EvalMechanics = ? WHERE Id = ?",
                    (evaluation["unique"], evaluation["rare"], evaluation["clauses"],
                     evaluation["variation"], None, None,  # EvalAvgLen, EvalReadability: no longer measured
                     evaluation["genre"], evaluation["tone"], _to_dt(evaluation["evaluatedAt"]),
                     _text_hash(text), evaluation["cefr"], evaluation["voice"],
                     evaluation["coherence"], evaluation["originality"],
                     evaluation["descriptive"], evaluation["mechanics"], draft_id))
        return _read_one(cur, draft_id)
    return _run(work)


def save_draft(user_id: str, draft_id: str, title: str, text: str, updated_ms: int,
               new_revisions: list[dict]) -> dict:
    """Create or update the draft's text and title, add the new revisions, trim to MAX_REVISIONS,
    and return the saved draft, with "created" True when it is new. The evaluation is not changed here."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    updated = _to_dt(updated_ms)

    def work(cur):
        # Lock the draft row (or the key where it would be) so two saves of one draft run one at a time.
        cur.execute("SELECT UserId FROM dbo.Drafts WITH (UPDLOCK, HOLDLOCK) WHERE Id = ?", (draft_id,))
        row = cur.fetchone()
        created = row is None
        if created:
            cur.execute("INSERT INTO dbo.Drafts (Id, UserId, Title, DraftText, CreatedAt, UpdatedAt) "
                        "VALUES (?, ?, ?, ?, ?, ?)", (draft_id, user_id, title, text, now, updated))
        elif row[0] != user_id:
            raise DraftNotFound(draft_id)
        else:
            cur.execute("UPDATE dbo.Drafts SET Title = ?, DraftText = ?, UpdatedAt = ? WHERE Id = ?",
                        (title, text, updated, draft_id))

        for rev in new_revisions:
            cur.execute("INSERT INTO dbo.DraftRevisions (DraftId, Label, RevisionText, WordCount, CreatedAt) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (draft_id, rev["label"], rev["text"], rev["words"], _to_dt(rev["at"])))

        cur.execute("DELETE FROM dbo.DraftRevisions WHERE DraftId = ? AND Seq NOT IN ("
                    "  SELECT TOP (?) Seq FROM dbo.DraftRevisions WHERE DraftId = ? ORDER BY Seq DESC)",
                    (draft_id, MAX_REVISIONS, draft_id))
        return {**_read_one(cur, draft_id), "created": created}
    return _run(work)


def delete_revision(user_id: str, draft_id: str, seq: int) -> None:
    """Delete one revision of the user's draft. The draft text is not changed. Deleting nothing is not an error."""
    def work(cur):
        cur.execute("DELETE r FROM dbo.DraftRevisions AS r JOIN dbo.Drafts AS d ON d.Id = r.DraftId "
                    "WHERE r.Seq = ? AND r.DraftId = ? AND d.UserId = ?", (seq, draft_id, user_id))
    _run(work)


def delete_draft(user_id: str, draft_id: str) -> None:
    """Delete the draft and, through ON DELETE CASCADE, its revisions. Deleting nothing is not an error."""
    def work(cur):
        cur.execute("DELETE FROM dbo.Drafts WHERE Id = ? AND UserId = ?", (draft_id, user_id))
    _run(work)
