# utils/data_manager.py
import json
import os

def save_json(file_path, data):
    """Save data to a JSON file"""
    # Ensure directory exists
    os.makedirs(os.path.dirname(file_path), exist_ok=True)
    # Write to a temp file, then swap it in, so a crash never leaves a half-written file.
    tmp_path = f"{file_path}.tmp"
    with open(tmp_path, 'w') as f:
        json.dump(data, f)
    os.replace(tmp_path, file_path)

def load_json(file_path, default=None):
    """Load data from a JSON file"""
    if default is None:
        default = {}
    try:
        with open(file_path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default
