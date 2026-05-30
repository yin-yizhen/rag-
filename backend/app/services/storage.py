from pathlib import Path
import re
import shutil


DATA_DIR = Path(__file__).resolve().parents[3] / "data" / "projects"
_INVALID_WINDOWS_CHARS = re.compile(r'[<>:"/\\|?*]')
_RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


class StorageService:
    def __init__(self, base_dir: str | Path = DATA_DIR):
        self.base_dir = Path(base_dir).resolve()

    def project_dir(self, project_id: str) -> Path:
        return self._checked_path(self._safe_component(project_id))

    def originals_dir(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "originals"

    def figures_dir(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "extracted" / "figures"

    def tables_dir(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "extracted" / "tables"

    def save_upload(
        self, project_id: str, file_id: str, filename: str, content: bytes
    ) -> Path:
        safe_project_id = self._safe_component(project_id)
        safe_file_id = self._safe_component(file_id)
        self._ensure_project_dirs(safe_project_id)
        safe_name = self.safe_filename(filename)
        path = self.originals_dir(safe_project_id) / safe_name
        if path.exists():
            path = self.originals_dir(safe_project_id) / f"{safe_file_id}_{safe_name}"
        path = self._ensure_under_base(path)
        path.write_bytes(content)
        return path

    def figure_path(self, project_id: str, file_id: str, page: int, index: int) -> Path:
        safe_project_id = self._safe_component(project_id)
        safe_file_id = self._safe_component(file_id)
        self._ensure_project_dirs(safe_project_id)
        return self._ensure_under_base(
            self.figures_dir(safe_project_id) / f"{safe_file_id}_p{page}_{index}.png"
        )

    def table_paths(self, project_id: str, table_object_id: str) -> tuple[Path, Path]:
        safe_project_id = self._safe_component(project_id)
        safe_table_object_id = self._safe_component(table_object_id)
        self._ensure_project_dirs(safe_project_id)
        table_dir = self.tables_dir(safe_project_id)
        return (
            self._ensure_under_base(table_dir / f"{safe_table_object_id}.csv"),
            self._ensure_under_base(table_dir / f"{safe_table_object_id}.json"),
        )

    def unlink_file(self, path: str | Path) -> None:
        file_path = self._ensure_under_base(Path(path))
        if file_path.is_file():
            file_path.unlink()

    def delete_project_dir(self, project_id: str) -> None:
        project_path = self.project_dir(project_id)
        resolved_base = self.base_dir.resolve()
        resolved_project = project_path.resolve(strict=False)
        expected_project = (resolved_base / self._safe_component(project_id)).resolve(
            strict=False
        )
        if resolved_project != expected_project or resolved_base not in resolved_project.parents:
            raise ValueError(f"Unsafe project directory delete target: {project_id!r}")
        if project_path.exists():
            shutil.rmtree(project_path)

    def safe_filename(self, filename: str) -> str:
        normalized = _INVALID_WINDOWS_CHARS.sub("_", filename).strip(" .")
        if not normalized:
            return "upload"

        path = Path(normalized)
        stem = path.stem if path.suffix else normalized
        if stem.upper() in _RESERVED_WINDOWS_NAMES:
            normalized = f"{stem}_{path.suffix}"
        return normalized or "upload"

    def _safe_component(self, value: str) -> str:
        component = str(value)
        if (
            not component
            or component in {".", ".."}
            or "/" in component
            or "\\" in component
            or Path(component).is_absolute()
        ):
            raise ValueError(f"Unsafe storage path component: {value!r}")
        return component

    def _ensure_project_dirs(self, project_id: str) -> None:
        self.base_dir.parent.mkdir(exist_ok=True)
        self.base_dir.mkdir(exist_ok=True)
        self.project_dir(project_id).mkdir(exist_ok=True)
        self.originals_dir(project_id).mkdir(exist_ok=True)
        extracted = self.project_dir(project_id) / "extracted"
        extracted.mkdir(exist_ok=True)
        self.figures_dir(project_id).mkdir(exist_ok=True)
        self.tables_dir(project_id).mkdir(exist_ok=True)

    def _checked_path(self, *parts: str) -> Path:
        return self._ensure_under_base(self.base_dir.joinpath(*parts))

    def _ensure_under_base(self, path: Path) -> Path:
        resolved_base = self.base_dir.resolve()
        resolved_path = path.resolve(strict=False)
        if resolved_path != resolved_base and resolved_base not in resolved_path.parents:
            raise ValueError(f"Storage path escapes base directory: {path}")
        return path


def get_default_storage_service() -> StorageService:
    return StorageService(DATA_DIR)


def project_dir(project_id: str) -> Path:
    return get_default_storage_service().project_dir(project_id)


def originals_dir(project_id: str) -> Path:
    return get_default_storage_service().originals_dir(project_id)


def figures_dir(project_id: str) -> Path:
    return get_default_storage_service().figures_dir(project_id)


def tables_dir(project_id: str) -> Path:
    return get_default_storage_service().tables_dir(project_id)


def save_upload(project_id: str, file_id: str, filename: str, content: bytes) -> Path:
    return get_default_storage_service().save_upload(project_id, file_id, filename, content)


def figure_path(project_id: str, file_id: str, page: int, index: int) -> Path:
    return get_default_storage_service().figure_path(project_id, file_id, page, index)


def table_paths(project_id: str, table_object_id: str) -> tuple[Path, Path]:
    return get_default_storage_service().table_paths(project_id, table_object_id)


def unlink_file(path: str | Path) -> None:
    get_default_storage_service().unlink_file(path)


def delete_project_dir(project_id: str) -> None:
    get_default_storage_service().delete_project_dir(project_id)
