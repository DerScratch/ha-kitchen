# Kitchen for Home Assistant

Manage recipes, track pantry stock, best-by dates and more in Home Assistant.

It has an item catalog, stock and recipes, and AI assistants such as Claude can import
recipes through Home Assistant. Recipes start timers that notify your phone. Meal planning
and shopping follow. How to use it is in the [documentation](kitchen/DOCS.md).

## Install

[![Add this repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FDerScratch%2Fha-kitchen)

Or add `https://github.com/DerScratch/ha-kitchen` under **Settings > Apps > App store >
⋮ > Repositories**. Then install **Kitchen**.

## Release

1. Merge the changes into `main`.
2. [Publish a release](https://github.com/DerScratch/ha-kitchen/releases/new) with a tag
   like `v0.1.0`. Its description becomes the changelog in Home Assistant.

The release workflow builds the image for 64-bit ARM and x86, publishes it, and then
raises the version in `kitchen/config.yaml`. Home Assistant offers the update once it
has seen that change. Never change that version by hand. Pre-releases are ignored. If the
release does not contain the latest `main`, the workflow stops before it builds anything.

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
