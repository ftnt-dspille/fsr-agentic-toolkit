# Ingestion: dedup, watermark, proof

A playbook that pulls from a feed on a schedule runs again and again, so it must not
create the same record twice.

- **Dedup by a unique key.** Give every ingested record the source's own id (for alerts,
  `sourceId`) and write it with an upsert: `create_record(upsert=true, key="sourceId")`, or
  `create_record(upsert=true, on_conflict="keep")` on that key. Never a
  plain `create_record` in a loop. `sourceId` on an alert is unique, so a repeat pull
  updates the row instead of adding one.
- **Last-pull watermark.** Store the time of the last successful pull (a `last_pull`
  value in the playbook's own store or a config record) and ask the source only for what
  is newer. Advance it only after the batch is written, so a failed run pulls the same
  window again instead of skipping it.
- **Prove it.** Run the ingestion twice on the same source window and count the records
  before and after: the second run must add zero and update in place. Show both counts.
  A count that doubles is a dedup failure, whatever the run's status says.
