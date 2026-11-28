-- Each diver's dives get a number, like a paper logbook ("Dive #12").
-- The dives table already holds data, so the new column starts empty (NULL),
-- every existing row is filled in, and only then the column becomes required.
ALTER TABLE dives ADD dive_number INT NULL;

-- SQL Server checks every statement in this file before it runs any of them, and at that
-- moment dive_number does not exist yet. EXEC runs its text as its own small batch that is
-- only checked when it runs, after the ALTER TABLE above has added the column.

-- Existing dives: numbered 1, 2, 3, ... per diver, oldest first (id breaks a tie).
EXEC('
    UPDATE dives SET dive_number = numbered.n
    FROM dives
    JOIN (SELECT id, ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY started_at, id) AS n
          FROM dives) AS numbered ON numbered.id = dives.id
');

EXEC('ALTER TABLE dives ALTER COLUMN dive_number INT NOT NULL');

-- A diver can never have two dives with the same number.
EXEC('CREATE UNIQUE INDEX ux_dives_user_dive_number ON dives (user_id, dive_number)');
