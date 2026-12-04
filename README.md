# SPA Converter

Small app that converts Thermo OMNIC `.SPA` spectra into HDF5 (`.h5`) or CSV files,
with the x-axis converted from wavenumbers (cm⁻¹) to energy (eV), and shows the spectra.

Each output file contains:

| Dataset    | Content                     |
|------------|-----------------------------|
| `energies` | photon energy in eV         |
| `spectrum` | intensity values            |

## Converting

1. Either drag `.SPA` files onto the window (or straight onto the history list): they are
   listed in the history in normal text, waiting to be converted. Or click **Browse…** (or
   drag a folder onto the window) to choose a folder with `.SPA` files.
2. Choose the options:
   - **Save as** `.h5` or `.CSV`
   - **Include subfolders** (off by default)
   - **Delete the .SPA files after converting** (on by default; a file is deleted only after
     it was converted successfully)
3. Click **Convert**. Dropped `.SPA` files are converted if there are any (each output is
   saved next to its `.SPA` file); otherwise the files of the chosen folder. Each name in the
   history turns blue when converted, grey when the output file already existed (it is
   skipped), red with the reason when it failed.

## Viewing spectra (Spectrum visualizer)

- Drag one or more already converted `.h5` / `.CSV` files onto the window. They are added to
  the history in blue and shown together; a file that cannot be read is added in red as
  `Corrupted: <file>`.
- Click any entry in the history (or use the arrow keys) to plot its spectrum on the right:
  energy (eV) on the bottom axis, wavelength (µm) on the top axis, in publication style.
- **Lock-in scale:** each spectrum is divided by the number between `_LIS=1x` (or
  `_LIS=1.0x`) and the next `_` in its file name (e.g. `sample_LIS=1x50_300K.h5` and
  `sample_LIS=1.0x50_300K.h5` are divided by 50; the scale is shown when you hover over the
  name). If the file name has no such number, the entry is shown in yellow with a ⚠ sign
  and the spectrum is plotted as it is, not divided.
- Select several entries (Ctrl-click / ⌘-click to add one, Shift-click for a range) to show
  all of them in the same plot, each in its own colour. There is no legend: each selected
  name in the history is highlighted with the colour of its line.
- **Normalize intensity (0 – 1)** under the plot scales each spectrum so that its minimum
  is 0 and its maximum is 1. Switching it keeps the zoomed energy range.
- The toolbar above the plot:
  - **Home** (house): back to the full spectrum.
  - **Pan** (arrows): drag the plot to move the displayed region.
  - **Zoom** (magnifying glass): draw a rectangle to zoom into it.
  - **Save as PDF** (download arrow): saves the current view as a PDF. With one spectrum
    it is saved next to the `.h5` / `.CSV` file, with the same name; with several, a window
    asks where to save it.
  - The cursor position (energy, intensity) is shown next to the tools.
- Click an axis label (Wavelength, Energy, PL Intensity) to rename it. The new name is
  kept for the other spectra until the app is closed.
- The left panel takes 40 % of the width and the visualizer 60 %; the window height
  follows the width so that the square plot always fits.
- **−** removes the selected entries from the history (the files themselves are kept);
  **Clear history** empties the list; **Show folder** opens the conversion folder.

## Files

| File                | Content                                   |
|---------------------|-------------------------------------------|
| `spa_converter.py`  | the app window (Qt / PySide6)             |
| `spa_core.py`       | reading `.SPA` files and writing h5 / CSV |
| `build_mac.sh`      | builds `dist/SPA Converter.app`           |
| `build_windows.bat` | builds `dist\SPA Converter.exe`           |

## Building

- **macOS:** run `./build_mac.sh` in this folder.
- **Windows:** double-click `build_windows.bat`.

The first build creates the `.venv-build` folder; later builds reuse it. You can delete
`.venv-build` and `build` at any time.

The apps are not signed: on macOS right-click the app → *Open* the first time; on Windows
click *More info → Run anyway* if SmartScreen warns.

## Running from source

```bash
pip install numpy h5py matplotlib PySide6-Essentials
python spa_converter.py
```
