from pathlib import Path

import pytest

from app.services.storage import DATA_DIR, StorageService


def test_default_data_dir_is_repo_root_absolute_path():
    assert DATA_DIR.is_absolute()
    assert DATA_DIR.name == "projects"
    assert DATA_DIR.parent.name == "data"


def test_save_upload_normalizes_windows_unsafe_filename(tmp_path):
    service = StorageService(tmp_path / "projects")

    path = service.save_upload("1", "2", 'bad<>:"/\\|?*.txt', b"content")

    assert path.name == "bad_________.txt"
    assert path.read_bytes() == b"content"
    assert path.parent == tmp_path / "projects" / "1" / "originals"


@pytest.mark.parametrize("filename", ["CON.txt", "nul", "COM1.pdf", "LPT9."])
def test_save_upload_avoids_windows_reserved_device_names(tmp_path, filename):
    service = StorageService(tmp_path / "projects")

    path = service.save_upload("1", "2", filename, b"content")

    assert path.name.upper().split(".")[0] not in {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "COM1",
        "COM2",
        "COM3",
        "COM4",
        "COM5",
        "COM6",
        "COM7",
        "COM8",
        "COM9",
        "LPT1",
        "LPT2",
        "LPT3",
        "LPT4",
        "LPT5",
        "LPT6",
        "LPT7",
        "LPT8",
        "LPT9",
    }
    assert path.read_bytes() == b"content"


def test_save_upload_falls_back_when_filename_normalizes_to_empty(tmp_path):
    service = StorageService(tmp_path / "projects")

    path = service.save_upload("1", "2", " ... ", b"content")

    assert path.name == "upload"
    assert path.read_bytes() == b"content"


@pytest.mark.parametrize(
    ("method_name", "args"),
    [
        ("project_dir", ("../outside",)),
        ("originals_dir", ("..\\outside",)),
        ("save_upload", ("1", "../file", "safe.txt", b"content")),
        ("figure_path", ("1", "..\\file", 1, 1)),
        ("table_paths", ("1", "../table")),
    ],
)
def test_storage_rejects_path_traversal_ids(tmp_path, method_name, args):
    service = StorageService(tmp_path / "projects")

    with pytest.raises(ValueError):
        getattr(service, method_name)(*args)


def test_unlink_file_removes_only_explicit_file_under_base(tmp_path):
    service = StorageService(tmp_path / "projects")
    path = service.save_upload("1", "2", "safe.txt", b"content")

    service.unlink_file(path)

    assert not path.exists()
    assert path.parent.exists()


def test_unlink_file_rejects_path_outside_base(tmp_path):
    service = StorageService(tmp_path / "projects")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside")

    with pytest.raises(ValueError):
        service.unlink_file(outside)

    assert outside.exists()


def test_delete_project_dir_removes_only_checked_project_directory(tmp_path):
    service = StorageService(tmp_path / "projects")
    path = service.save_upload("1", "2", "safe.txt", b"content")

    service.delete_project_dir("1")

    assert not path.exists()
    assert not (tmp_path / "projects" / "1").exists()
    assert (tmp_path / "projects").exists()


def test_delete_project_dir_rejects_path_traversal_id(tmp_path):
    service = StorageService(tmp_path / "projects")

    with pytest.raises(ValueError):
        service.delete_project_dir("../outside")
