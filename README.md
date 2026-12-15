# ComfyUI-WaveSpeed-Image-Edit

Two ComfyUI nodes for editing existing images through the [WaveSpeed AI API](https://wavespeed.ai/docs/).
Choose an editor from a local dropdown and ComfyUI shows its supported controls. Both nodes load
offline, including the model list. Running an edit requires a WaveSpeed API key and credits.

**Independent project.** We are not associated with, endorsed by, or supported by WaveSpeed AI.
WaveSpeed AI maintains its own [official ComfyUI node pack](https://github.com/WaveSpeedAI/wavespeed-comfyui).

## Install

Search for **ComfyUI-WaveSpeed-Image-Edit** in ComfyUI Manager or clone the repository.

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/fraudrice/ComfyUI-WaveSpeed-Image-Edit.git
```

Restart ComfyUI and refresh the browser. This pack uses ComfyUI's V3 node API, including
DynamicCombo and Autogrow. It was tested with ComfyUI 0.49.0 and frontend 1.61.21.
It uses the Python packages that ship with ComfyUI.

### API key

Create a key at [WaveSpeed API Keys](https://wavespeed.ai/accesskey). Choose one of these methods.

- In **Settings → WaveSpeed → WaveSpeed API Key**, paste the key and click **Save**.
  If the official WaveSpeed pack is installed, its existing setting is shared automatically.
- Set `WAVESPEED_API_KEY` in the environment that runs ComfyUI.
- Create `config.json` in this pack's directory with `{"api_key": "your-key"}`.

The environment variable takes priority, followed by the loaded official pack's key and then
this pack's `config.json`. The standalone Settings control writes to that file on the server.
The file is gitignored. The key stays out of workflows. Anyone who can run workflows on the
same ComfyUI server can use the configured account, so only share it with people you trust.

## First edit

1. Connect **Load Image** to the `image` input of **WaveSpeed Edit Image**.
2. Pick an editor such as `google/nano-banana-pro/edit` and enter an instruction such as
   “Make the cup cobalt blue. Keep the lighting, reflections and background unchanged.”
3. Connect `images` to **Preview Image** or **Save Image** and run the workflow.

For a local edit, choose **WaveSpeed Masked Edit** and connect a ComfyUI `MASK` as well.
Paint white where the image should change. The pack resizes the mask to the first image,
thresholds it at 0.5 and reverses it for Ideogram's black-to-edit convention. A mask must contain
both selected and unselected pixels. Erasers such as `bria/eraser` can work without a prompt.

## Nodes

Find both nodes under **WaveSpeed Image Edit**. The [bundled catalog](wavespeed_api/models.json)
is updated between releases. Version 0.1.0 includes 130 distinct endpoints, with 12 supporting both modes.

| Node | Editors | Examples |
| --- | ---: | --- |
| WaveSpeed Edit Image | 126 | Nano Banana, Seedream, GPT Image, Krea, FLUX Kontext, Qwen Image, WAN, Kling |
| WaveSpeed Masked Edit | 16 | FLUX Fill, FLUX 3.1, Ideogram 4.5 and 4.6, BRIA FIBO, Nano Banana 3, GPT Image 2.5 and 2.6 |

- **References.** Connect additional images in order. New sockets appear up to the selected
  editor's limit. The first item of the `image` batch is the source. Remaining items are references,
  followed by images from the extra sockets. One execution submits one edit.
- **Seed and retries.** Set **control after generate** to **randomize** for a fresh request each run,
  or choose **fixed** to reuse ComfyUI's cached result while inputs stay unchanged. Changing the seed
  triggers a new request on every editor. Endpoints that declare `seed` also receive its value.
  Other models may produce different results for identical inputs.
- **Safety.** Controls appear when an endpoint exposes adjustable safety parameters.
  Provider content policies still apply.
- **Size.** When width and height are available, set both to zero for the model's default size
  or set both to explicit pixel dimensions. Some models offer aspect ratio and resolution instead.
- **LoRAs.** For the `loras` field, use one public weights URL or path per line, optionally followed
  by a space and scale, for example `https://example.org/style.safetensors 0.8`.
- **Advanced options.** `extra_json` overrides supported non-media parameters such as
  `{"quality":"high"}`. Use it for fields such as FLUX 3.1 `bounding_boxes`. The node manages
  media and seed separately. Keep credentials out of this field because it is saved in the workflow.

Both nodes return an RGB `IMAGE` batch, a `STRING` of original result URLs (one per line) and a
`MASK` for output transparency (1 means fully transparent). When results differ in size, the batch
uses the first result's dimensions. The URLs point to the original files.

## Costs and privacy

Each uncached run uploads the input images and any mask to WaveSpeed, then submits a **paid** edit.
[WaveSpeed's upload guide](https://wavespeed.ai/docs/upload-files) describes storage and retention.
Save results locally if you want to keep them.

ComfyUI's cancel button and the node's `timeout` stop waiting locally. A remote job can still finish
and be billed. The node retries temporary polling errors and never automatically resubmits an edit.
If submission fails, check [WaveSpeed History](https://wavespeed.ai/history) before trying again.
See [WaveSpeed's retry guidance](https://wavespeed.ai/docs/submit-task).

## Catalog updates

[Sync WaveSpeed models](https://github.com/fraudrice/ComfyUI-WaveSpeed-Image-Edit/actions/workflows/sync-models.yml)
checks the [List Models API](https://wavespeed.ai/docs/list-models) every Monday at 06:23 UTC.
Maintainers can also select **Run workflow** on `main`. This only reads schemas and never submits an edit.

If the catalog changes, the workflow increments the patch version, tests every editor in ComfyUI
and opens or updates one pull request on `automation/wavespeed-models`. Review the widget order,
model limits and removals. A refresh that would remove more than 10% of editors stops for investigation.
Unchanged catalogs produce no commit or release.

Merging a catalog change into `main` starts [Publish catalog to Comfy Registry](https://github.com/fraudrice/ComfyUI-WaveSpeed-Image-Edit/actions/workflows/publish-catalog.yml).
It tests the merged nodes again, checks the ZIP and uploads the version in `pyproject.toml`.
The registry reviews uploads separately. Git installs can pull the change immediately.

The workflows use two GitHub Actions secrets, `WAVESPEED_API_KEY` for discovery and
`COMFY_REGISTRY_TOKEN` for publishing. GitHub supplies the token for repository updates.
Enable **Allow GitHub Actions to create and approve pull requests** in **Settings → Actions → General**
for automatic PRs. If disabled, the sync summary links to the branch so a maintainer can open the PR.

### Local development

Set `WAVESPEED_API_KEY` or pass `--from-file` with a saved List Models response.
For a manual release, commit the generated `models.json` and `pyproject.toml` together.
Omit `--bump-version` to inspect catalog changes without preparing a release.

```bash
python -m unittest discover -s tests -p 'test_sync_models.py'
python tools/sync_models.py --bump-version
python tests/check_nodes.py /path/to/ComfyUI
```

Run the offline checks with ComfyUI's Python. They build both node schemas, check all model
payloads, and simulate uploads, polling and downloads without sending images or using credits.

## License

[GNU General Public License v3.0](LICENSE). Portions adapted from
[ComfyUI-Krea-API](https://github.com/fraudrice/ComfyUI-Krea-API) retain their
[MIT notice](LICENSE-Krea).
