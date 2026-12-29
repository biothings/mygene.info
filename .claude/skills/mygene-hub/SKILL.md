---
name: mygene-hub
description: Start, watch and check dumps and uploads on the production MyGene.info hub, and read its logs, job history and loaded records. Use when asked to dump or upload a source in production, to follow or debug a running job, or to check what a source loaded. Runs on the hub's server. Not for a hub running locally, and not for changing dumper, uploader or parser code.
---

# /mygene-hub — run and watch jobs on the production hub

Invocation: `/mygene-hub [what to do]`, for example `/mygene-hub dump uniprot` or `/mygene-hub what is running`

## Setup

- `MYGENE_HUB_URL` holds the hub's address: `http://<server>:<HUB_API_PORT>`. Use the server's name, not `localhost`: servers can share a home directory, and with it `~/.claude/settings.json`. If it isn't set, ask the user for the port and have the address added under `env` in `~/.claude/settings.json`. The hub also logs it when it starts: `Starting Hub API server on port …`. This repo is public: never write the address into it.
- `hub.sh` means `${CLAUDE_SKILL_DIR}/hub.sh`. It runs `biothings-cli hub` against `MYGENE_HUB_URL` through `uvx`, so [uv](https://docs.astral.sh/uv/) must be installed. Don't call `biothings-cli hub` directly: without an address it uses port 7080, which may be another hub.

## Tools

| Task | Command |
|---|---|
| Start a dump or upload | `hub.sh run --no-wait dump <source>` |
| Wait for a job to finish | `hub.sh history <id> --wait`, as a background task |
| What is running | `hub.sh jobs`: the step each worker is on, scheduled dumps and builds included. `hub.sh run source_summary` shows a status of `downloading` or `uploading`, but not a dump that is still checking for new data |
| Why a job failed | `hub.sh history <id> -v` |
| Release, status, dates (UTC) and record counts of each source | `hub.sh run source_summary` |
| Dump log | `curl -s "$MYGENE_HUB_URL/log/dataload/dump_<source>.log?lines=100"` |
| Upload log | the same with `upload_<source>.<uploader>.log`, or `upload_<source>.log` if the uploader has the source's name |
| Names of the logs | `curl -s "$MYGENE_HUB_URL/logs/dataload?json"` |
| Live log of the whole hub | `sudo journalctl -f -u <unit>`, as a background task. Don't add or change options: `sudo` may allow only this form, and without `sudo` the log looks empty. `systemctl list-units '*mygene*'` gives the unit: leave out the `.service` at its end, or `sudo` may refuse |
| Contents of the loaded records | `mongosh`, see [Check the result](#check-the-result) |

The times in the logs are in the server's own time zone, not in UTC like the dates in `source_summary`.

`source_summary` prints every source. For one:

```sh
hub.sh run source_summary | sed -n '/^  "<source>": {/,/^  }/p'
```

`hub.sh help <command>` describes a command as this hub has it; read it before using a command that isn't listed here. The [CLI tutorial](https://docs.biothings.io/en/latest/tutorial/cli.html#run-commands-on-a-running-hub) covers the rest. Options of `run` itself go before the hub's command, as `--no-wait` does above.

`history` lists the commands launched on the hub and the uploads that follow a dump. It doesn't list scheduled dumps, and most sources have one: see `SCHEDULE` in the source's dumper.

## Sources and uploaders

A source has one dumper and one or more uploaders, in `src/hub/dataload/sources/<folder>/` or `src/plugins/<source>/`. Its name is the dumper's `SRC_NAME`, which can differ from the folder's. Each uploader has its own status, log and MongoDB collection, named after the uploader: `ensembl` loads `ensembl_gene`, `ensembl_acc` and others, and there is no `ensembl` collection.

Before dumping or uploading a source, look in its code for:

- `get_src_dump`: it reads another source's files. For example, `uniprot_pdb` copies a file that the upload of `uniprot` writes. Check the state of that source first. Look in the code it imports from other sources too: the uploaders of `ensembl_fungi`, `ensembl_metazoa`, `ensembl_plant` and `ensembl_protists` come from `ensembl`, which can read the files of `ncbi_gene`.
- `DISABLED = True`: the dump does nothing. The records are only in MongoDB and can't be downloaded again.
- `Manually download from`: the dump only fetches a small file, and someone has to put the data in the source's folder by hand.

## Settings

Read these in [config_hub.py](../../../src/config_hub.py) each time instead of assuming their values:

| Setting | What it is |
|---|---|
| `HUB_DB_BACKEND["uri"]` | MongoDB address, complete with `mongodb://` and its options. Keep it in quotes in a shell |
| `DATA_SRC_DATABASE` | database with each uploader's records, in a collection named after the uploader, and its archives |
| `DATA_HUB_DB_DATABASE` | database with the state of each source's dump and upload, in `src_dump` |

These aren't in `config_hub.py`. Ask the hub, one name at a time: `hub.sh run config LOG_FOLDER`.

| Setting | What it is |
|---|---|
| `LOG_FOLDER` | log files on the hub's server |
| `DATA_ARCHIVE_ROOT` | downloaded files on the hub's server |

The server can override `config_hub.py` too. If something isn't where it says, ask the hub the same way.

## Start and watch a job

1. Note the source's release, record counts and dates from `source_summary`. Check there that it isn't `downloading` or `uploading` already, and with `hub.sh jobs` that no worker is on it.
2. Start the job with `--no-wait` and keep the ID it prints. If the hub doesn't answer in time, look in `history` before trying again: the job may have started.
3. Run `hub.sh history <id> --wait` as a background task, one per job. It ends when the job ends, with an error code if the job failed, and it keeps trying for 15 minutes if the hub can't be reached. Don't poll as well.
4. Read the end of the dump log. `Nothing to dump` means the source has no new release: the job succeeds and no upload follows. `dump <source> --force` downloads it again, if the user wants that.
5. A successful dump with new data starts its upload within seconds, as a separate job: `upload_src('<source>')`. It covers all the uploaders of the source. Find its ID with `hub.sh history --search <source>` and wait for it the same way. Dumpers with `AUTO_UPLOAD = False` don't start one.
6. An upload waits while a build is running, which can take many hours. If `hub.sh jobs` shows the category `builder`, tell the user instead of treating the upload as stuck.

## Check the result

A finished job doesn't prove there is new data. A failed dump leaves the old records in place, and `source_summary` can still show an earlier success.

1. In `source_summary`, the download date and the upload date of every uploader must be later than the start of the job. Compare the release and the record counts with those from before.
2. Read the upload log of each uploader for errors.
3. Compare the records with those they replaced, which the upload log names: `Renaming collection '<uploader>' to '<uploader>_archive_…'`. This counts the records that have each field, and each field directly inside those, such as `uniprot.TrEMBL`; `_id` gives all the records:

   ```sh
   mongosh --quiet "<uri>" --eval '
     const s = db.getSiblingDB("<DATA_SRC_DATABASE>");
     const inner = {$reduce: {input: {$cond: [{$isArray: "$f.v"}, "$f.v", ["$f.v"]]}, initialValue: [], in: {$setUnion: ["$$value", {$cond: [{$eq: [{$type: "$$this"}, "object"]}, {$map: {input: {$objectToArray: "$$this"}, as: "e", in: {$concat: [".", "$$e.k"]}}}, []]}]}}};
     const count = [{$project: {f: {$objectToArray: "$$ROOT"}}}, {$unwind: "$f"}, {$project: {k: "$f.k", p: {$concatArrays: [[""], inner]}}}, {$unwind: "$p"}, {$group: {_id: {$concat: ["$k", "$p"]}, records: {$sum: 1}}}, {$sort: {_id: 1}}];
     for (const c of ["<archive collection>", "<uploader>"]) print(c, JSON.stringify(Object.fromEntries(s[c].aggregate(count).toArray().map(f => [f._id, f.records]))));'
   ```

   Over a few million records, put `{$sample: {size: 400000}}` first in `count` and compare shares. Changes deeper than that don't show: look at some records for those.
4. Look at a few records behind every change you can't explain. Report counts before and after, and say what you didn't check.

MongoDB is for reading only.

## After an interruption

- **New session:** the background waits are gone, the jobs aren't. List them with `hub.sh history --running` and start a wait for each.
- **Hub restart:** it cancels the running dumps and uploads and empties `history`. Start them again once the user agrees.
- **Code change:** `USE_RELOADER` is off in `config_hub.py`, so the hub keeps running the code it started with until it is restarted. After a pull, tell the user if a job would still use the old code.

## Ask the user first

- Starting or stopping a dump, upload or build, unless they just asked for it. Report a failed job before you repeat it.
- Restarting the hub, or pulling into its checkout.
- Anything the CLI refuses without `--yes`.

## Never

- Read or print `src/config.py`, the server's own configuration, or key files. `cat src/*.py` and `grep -r` over `src` print it too, so name the files you read.
- Import or run the hub's code to look something up. Its configuration connects to the production database.
- Put server names or addresses in commits, pull requests or comments.
