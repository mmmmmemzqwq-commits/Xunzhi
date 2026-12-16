ALTER TABLE l_rounds ADD COLUMN generation INTEGER NOT NULL DEFAULT 0 CHECK(generation>=0);
ALTER TABLE l_rounds ADD COLUMN restarted_from TEXT REFERENCES l_rounds(id);
DROP INDEX l_one_daily;
CREATE UNIQUE INDEX l_one_daily ON l_rounds(learner,day,generation) WHERE stage='daily';
