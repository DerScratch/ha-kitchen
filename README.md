# Kitchen for Home Assistant

Manage recipes, track pantry stock, best-by dates and more in Home Assistant.

It has an item catalog, stock and recipes, and AI assistants such as Claude can import
recipes through Home Assistant. Recipes start timers that notify your phone. Plan meals, and
Kitchen puts what is missing on your shopping list. How to use it is in the
[documentation](kitchen/DOCS.md).

## Install

[![Add this repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FDerScratch%2Fha-kitchen)

Or add `https://github.com/DerScratch/ha-kitchen` under **Settings > Apps > App store >
⋮ > Repositories**. Then install **Kitchen**.

## Release

Merge a pull request that puts the new version and its notes in [`RELEASE.md`](RELEASE.md).
The notes become the changelog in Home Assistant. The pull request can also contain the
changes themselves.

The release workflow builds the image for 64-bit ARM and x86, publishes it, raises the
version in `kitchen/config.yaml` and creates the GitHub release. Home Assistant offers the
update once it has seen the raised version. Never change that version by hand. Changes to
`RELEASE.md` that keep a released version publish nothing. If a job fails, re-run the
failed jobs.

**First release only:** GitHub may keep the new image private. The last job then fails
with a link to the setting. Make the image public there and re-run the failed job.

## Develop

Needs Python 3.14.

```sh
pip install -r requirements-dev.txt
pytest
mkdir -p data
cd kitchen/app
KITCHEN_DATA_DIR=../../data python -m kitchen
```

Then open <http://localhost:8099>. The MCP server is at `/mcp` and needs the access key from
the `setting` table as a bearer token. `tests/smoke_test.sh IMAGE` checks a built image.
