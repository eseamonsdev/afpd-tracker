-- Reviewer attribution is independent of the transcript verification flag.
ALTER TABLE radio_clips ADD COLUMN reviewer TEXT;
