"""
Helpers for writing metadata to QCoDeS datasets.
"""

import numpy as np


def add_metadata(dataset, metadata: dict) -> None:
    """
    Add every entry of `metadata` to a QCoDeS dataset.

    QCoDeS stores metadata in SQLite, which has no boolean type, so True/False would
    come back as 1/0. Booleans are therefore stored as the strings "True" / "False".
    """
    for key, value in metadata.items():
        if isinstance(value, (bool, np.bool_)):
            value = str(bool(value))
        dataset.add_metadata(key, value)


def print_metadata(metadata: dict) -> None:
    """Print the metadata to the console, one entry per line."""
    print("\nMetadata:\n")
    for key, value in metadata.items():
        print(f"    {key}: {value}")
    print()
