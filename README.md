# boardsurvey
A KiCad plugin to help assess and plan HDI layouts.

boardsurvey generates a heatmap of signal density/copper utilization across the PCB to indicate high traffic zones and help with splitting signals across multi-layer designs.

> **Status:** development. Version 0.1.0 installs the toolbar button and connects to KiCad. The analysis is not implemented yet. The full specification is in [docs/SPEC.md](docs/SPEC.md).

## Inputs
- PCB (inferred from open files)
- Copper Layers to Analyze: You can use all copper layers or restrict the analysis to any subset of layers as desired
- Grid Size: Determines the x-y size of the analysis square. Defaults to 1.5mm. Remember, this square also cuts vertically across all layers selected for analysis
- Output Color Scale: Defaults to a red-green gradient. Red indicates high utilization of available area, green indicates lower.
- Normalized/Absolute: If normalized scale is selected, either end of the gradient is pegged to the highest and lowest value in the dataset. For absolute, Red always equates to 100% and green to 0%

## Outputs

Example to be generated. The planned outputs are a preview window, a PNG image, a CSV file with one row for each grid square, and an optional overlay on the board. Refer to [docs/SPEC.md, section 8](docs/SPEC.md#8-outputs).

## Methodology
This tool sections the PCB into an analysis grid and calculates the utilized copper area across all selected layers. For instance, on a two layer board with a 100% coverage plane on one layer/nothing on the other, the tool would report 50% copper coverage for each grid square.

A normalized scale shows the relative difference between areas of the same board. An absolute scale gives colors with the same meaning on all boards. The exact calculation is in [docs/SPEC.md, section 6](docs/SPEC.md#6-calculation).

## Requirements

- KiCad 10.0 or later. boardsurvey uses the KiCad IPC API. It does not use the old SWIG Python API, which KiCad 11 removes.
- The KiCad API server. Turn it on in **Preferences > Preferences > Plugins > Enable KiCad API**. The Plugin and Content Manager asks you to do this when you install boardsurvey.
- Linux only: the wxPython package of your distribution (for example, `python3-wxgtk4.0`). KiCad uses the system Python on Linux.

## Installation

### From the boardsurvey repository (recommended)

1. In the KiCad project manager, open **Plugin and Content Manager**.
2. Click **Manage...** (next to the repository list).
3. Click **+** and add this URL:

   ```
   https://raw.githubusercontent.com/loganrf/boardsurvey/pcm/repository.json
   ```

4. Click **Save**.
5. Select **boardsurvey** in the repository list.
6. On the **Plugins** tab, find **boardsurvey** and click **Install**.
7. Click **Apply Pending Changes**.
8. Open the PCB Editor. The boardsurvey button is on the top toolbar.

KiCad installs the plugin in `<KiCad 3rd party folder>/plugins/com_github_loganrf_boardsurvey/`. It also makes a Python environment for the plugin and installs its dependencies. The first start can take some seconds.

To get updates, open the Plugin and Content Manager again. KiCad shows the new versions on the **Installed** tab.

### From a file

1. Download `boardsurvey-<version>.zip` from the [releases page](https://github.com/loganrf/boardsurvey/releases).
2. In the Plugin and Content Manager, click **Install from File...** and select the file.

Do not extract the file. KiCad needs the archive.

## Repository layout

```
package/                   Contents of the package archive
├── metadata.json          PCM metadata. The version number is here.
├── plugins/               Installed as the plugin folder
│   ├── plugin.json        IPC plugin manifest (action, entry point, icons)
│   ├── requirements.txt   Python dependencies (binary wheels only)
│   ├── main.py            Entry point that KiCad starts
│   ├── icons/             Toolbar icons
│   └── boardsurvey/       Python package
└── resources/icon.png     Icon in the Plugin and Content Manager
tools/build_pcm.py         Builds the archive and the PCM repository files
tests/                     Unit tests (pytest)
docs/SPEC.md               Specification
.github/workflows/         CI, and the release that publishes the "pcm" branch
```

## Development

Run the tests:

```bash
python -m pip install pytest jsonschema
```

```bash
python tools/build_pcm.py fetch-schemas
```

```bash
KICAD_SCHEMA_DIR=.schemas python -m pytest
```

Build the package archive in `dist/`:

```bash
python tools/build_pcm.py package
```

Test the installation before a release. This command serves a test repository on your computer:

```bash
python tools/build_pcm.py serve
```

Add `http://127.0.0.1:8000/repository.json` in the Plugin and Content Manager, then install boardsurvey from it. Remove the test repository after the test.

Each CI run also attaches the package archive as the `boardsurvey-pcm-package` artifact. Extract the artifact, then use the archive in it with **Install from File...**.

## Release

1. Change the version in `package/metadata.json` and in `package/plugins/boardsurvey/__init__.py`. Both must be the same.
2. Set the version `status`: `development`, `testing`, or `stable`.
3. Merge the change into `main`.
4. Push a tag with the same version:

   ```bash
   git tag v0.1.0
   ```

   ```bash
   git push origin v0.1.0
   ```

The release workflow then does these steps:

1. It validates the package and stops if the tag and the version are different.
2. It makes a GitHub release with the package archive.
3. It adds the version to `packages.json` on the `pcm` branch, and updates `repository.json` and `resources.zip`. It makes the `pcm` branch at the first release.

Do not edit the `pcm` branch manually.

## License

MIT. Refer to [LICENSE](LICENSE).
