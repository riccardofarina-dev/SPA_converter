"""SPA -> h5 / CSV conversion used by spa_converter.py.

Wavenumbers (cm^-1) are converted to photon energy (eV) and the spectrum
is reversed so that it follows increasing energy.
"""
import csv
import os
import struct

import h5py
import numpy as np

H_EV_S = 4.135667696e-15   # Planck's constant in eV·s
C_CM_S = 2.99792458e10     # speed of light in cm/s

# Result codes returned by convert_file()
CREATED = "created"
EXISTS = "exists"
ERROR = "error"


def wavenumber_to_ev(wavenumbers):
    return H_EV_S * C_CM_S * wavenumbers


def output_path(spa_path, output_format):
    ext = ".CSV" if output_format == "CSV" else ".h5"
    return os.path.splitext(spa_path)[0] + ext


def find_spa_files(folder, include_subfolders=True):
    """All .spa files in folder (any upper/lower case), sorted by path."""
    found = []
    for root, dirs, files in os.walk(folder):
        dirs.sort()
        found.extend(os.path.join(root, f) for f in sorted(files)
                     if os.path.splitext(f)[1].lower() == ".spa")
        if not include_subfolders:
            break
    return found


def read_spa(path):
    """Return (energies_eV, spectrum) of an OMNIC .SPA file, ordered by increasing energy."""
    with open(path, "rb") as f:
        if f.read(18).rstrip(b"\x00") != b"Spectral Data File":
            raise ValueError("not an OMNIC SPA file")

        f.seek(0x120)
        number_of_sections = struct.unpack("<4H2I", f.read(16))[3]

        spectrum = None
        wavenumbers = None
        for i in range(number_of_sections):
            f.seek(0x130 + 16 * i)
            sec_type, offset, length, _, _ = struct.unpack("<hIIHl", f.read(16))
            if sec_type == 3:  # spectrum data
                f.seek(offset)
                spectrum = np.frombuffer(f.read(length), dtype=np.float32, count=length // 4)
            elif sec_type == 2:  # measurement settings
                f.seek(offset)
                _, points = struct.unpack("<II", f.read(8))
                f.seek(offset + 16)
                first, last = struct.unpack("<2f", f.read(8))
                wavenumbers = np.linspace(last, first, points)

    if spectrum is None or wavenumbers is None:
        raise ValueError("spectrum data or wavenumber axis missing")
    return wavenumber_to_ev(wavenumbers), spectrum[::-1]


def read_output(path):
    """Read back (energies_eV, spectrum) from a converted .h5 or .CSV file."""
    if os.path.splitext(path)[1].lower() in (".h5", ".hdf5"):
        with h5py.File(path, "r") as fh:
            return fh["energies"][()], fh["spectrum"][()]
    data = np.loadtxt(path, delimiter=",", ndmin=2)
    return data[:, 0], data[:, 1]


def convert_file(spa_path, output_format="h5", delete_original=False):
    """Convert one file. Returns (CREATED | EXISTS | ERROR, message)."""
    out = output_path(spa_path, output_format)
    if os.path.exists(out):
        return EXISTS, f"{os.path.basename(out)} already exists"
    try:
        energies, spectrum = read_spa(spa_path)
        if output_format == "CSV":
            with open(out, "w", newline="") as fh:
                csv.writer(fh).writerows(zip(energies, spectrum))
        else:
            with h5py.File(out, "w") as fh:
                fh.create_dataset("energies", data=energies)
                fh.create_dataset("spectrum", data=spectrum)
    except Exception as exc:
        # do not leave a half-written output file behind
        if os.path.exists(out):
            try:
                os.remove(out)
            except OSError:
                pass
        return ERROR, str(exc) or exc.__class__.__name__

    if delete_original:
        try:
            os.remove(spa_path)
        except OSError as exc:
            return CREATED, f"converted, but the .SPA file could not be deleted ({exc})"
    return CREATED, "converted"

