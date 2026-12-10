"""Checks content/config consistency in the rendered template, not the rendering itself.

Generic by design: every check here operates on whatever got rendered, rather
than hardcoding this repo's specific doc set; see answer_matrix.py for the
repo-specific piece, which a child template should edit alongside its own copier.yml
changes.
"""

import json
import re
import tomllib
from pathlib import Path

import pytest
import yaml
from conftest import RELEASE_FILES, RENDERABLE_ANSWERS, _render, _run


def _extract_nav_paths(nav: list) -> list[str]:
    """Recursively collect every doc path referenced in a zensical nav.

    Returns:
        Every path string found, however deeply nested under section titles.

    """
    paths = []
    for entry in nav:
        if isinstance(entry, str):
            paths.append(entry)
        elif isinstance(entry, dict):
            for value in entry.values():
                if isinstance(value, str):
                    paths.append(value)
                elif isinstance(value, list):
                    paths.extend(_extract_nav_paths(value))
    return paths


def _load_nav(root: Path) -> tuple[Path, list] | None:
    """Load zensical.toml's docs_dir and nav, if both are configured.

    Returns:
        A (docs_dir, nav) tuple, or None if there's no zensical.toml or no nav defined
        (an absent nav means every file under docs_dir is auto-included by default, so
        there's nothing for either completeness check below to verify).

    """
    zensical_toml = root / "zensical.toml"
    if not zensical_toml.is_file():
        return None
    project = tomllib.load(zensical_toml.open("rb")).get("project", {})
    nav = project.get("nav")
    if not nav:
        return None
    return root / project.get("docs_dir", "docs"), nav


def _check_nav_completeness(root: Path) -> list[str]:
    """Verify every path zensical.toml's nav references exists under docs_dir.

    Neither `zensical build` nor `lychee` catch this: a build with a nav entry pointing
    at a missing file produces no warning, and lychee only checks links *within*
    existing files, never the nav config itself.

    Returns:
        One error string per nav entry pointing at a missing file.

    """
    loaded = _load_nav(root)
    if loaded is None:
        return []
    docs_dir, nav = loaded
    return [
        f"nav entry {rel_path!r} does not exist at {docs_dir / rel_path}"
        for rel_path in _extract_nav_paths(nav)
        if not (docs_dir / rel_path).is_file()
    ]


def _check_docs_in_nav(root: Path) -> list[str]:
    """Verify every markdown file under docs_dir is reachable from zensical.toml's nav.

    The inverse of _check_nav_completeness: catches a doc page that got added but never
    wired into the nav, so it renders but nobody can navigate to it.

    Returns:
        One error string per markdown file missing from the nav.

    """
    loaded = _load_nav(root)
    if loaded is None:
        return []
    docs_dir, nav = loaded
    nav_paths = {Path(p) for p in _extract_nav_paths(nav)}
    return [
        f"{md_file.relative_to(docs_dir)} is not referenced anywhere in the nav"
        for md_file in docs_dir.rglob("*.md")
        if md_file.relative_to(docs_dir) not in nav_paths
    ]


@pytest.mark.parametrize("answers", RENDERABLE_ANSWERS, ids=lambda a: a["id"])
def test_nav_completeness(template_source, tmp_path, answers):
    """Verify zensical.toml's nav and the rendered docs/ tree agree both ways."""
    dest = tmp_path / "out"
    _render(template_source, dest, answers)
    errors = _check_nav_completeness(dest) + _check_docs_in_nav(dest)
    # S101: `assert` is the normal, expected way to fail a pytest test.
    assert not errors, "\n\n".join(errors)  # noqa: S101


def _entry_tool(entry: str) -> str | None:
    """Extract the tool name from a `mise x -- <tool> ...` prek hook entry.

    Returns:
        The tool name, or None if the entry doesn't follow that pattern (e.g. a hook
        that isn't backed by a mise-managed CLI at all).

    """
    prefix = "mise x -- "
    if not entry.startswith(prefix):
        return None
    return entry[len(prefix) :].split()[0]


def _check_hook_tools_available(prek_toml: Path, mise_toml: Path) -> list[str]:
    """Verify every local prek hook's tool is installed in mise.toml.

    prek.toml.jinja gates each hook on the same condition as its tool's entry in
    mise.toml.jinja (ruff-check and ruff-format on `is_template`, actionlint on
    `is_template or using_github`), so every hook present in a render must have its
    tool, without guessing whether the hook would match a file. This catches a tool
    missing from mise.toml for one answer combination, such as actionlint for an Azure
    DevOps Template project.

    Returns:
        One error string per hook whose tool isn't installed.

    """
    if not prek_toml.is_file() or not mise_toml.is_file():
        return []
    prek_config = tomllib.load(prek_toml.open("rb"))
    mise_config = tomllib.load(mise_toml.open("rb"))

    # "aqua:owner/repo" / "pipx:name" / a plain tool name -> the leaf tool identifier,
    # matching what `mise x -- <tool>` invokes.
    installed_tools = {
        re.split(r"[:/]", name)[-1] for name in mise_config.get("tools", {})
    }

    errors = []
    checked = 0
    for repo in prek_config.get("repos", []):
        if repo.get("repo") != "local":
            continue
        for hook in repo.get("hooks", []):
            tool = _entry_tool(hook.get("entry", ""))
            if tool is None:
                continue
            checked += 1
            if tool not in installed_tools:
                errors.append(
                    f"hook {hook['id']!r} needs {tool!r}, which isn't in "
                    "mise.toml's [tools]"
                )
    # A render with no matching entries means _entry_tool's pattern drifted from the
    # hook entry format, which would otherwise make this check silently pass.
    if not checked:
        errors.append("no local prek hook entry matched the `mise x -- <tool>` pattern")
    return errors


@pytest.mark.parametrize("answers", RENDERABLE_ANSWERS, ids=lambda a: a["id"])
def test_hook_tools_available(template_source, tmp_path, answers):
    """Verify every prek hook in the render has its tool installed."""
    dest = tmp_path / "out"
    _render(template_source, dest, answers)
    errors = _check_hook_tools_available(
        dest / ".config" / "prek.toml", dest / "mise.toml"
    )
    # S101: `assert` is the normal, expected way to fail a pytest test.
    assert not errors, "\n\n".join(errors)  # noqa: S101


def _check_python_lint_clean(dest: Path) -> list[str]:
    """Run the render's own ruff hooks over its rendered Python files.

    A `.py.jinja` file escapes this repo's own ruff hooks, which skip `.jinja`, so
    only a project that renders it and runs ruff (a Template one) finds out that its
    rendered form fails them.

    Returns:
        One error string per failing ruff command, with its output.

    """
    ruff_toml = dest / ".config" / "ruff.toml"
    if not ruff_toml.is_file():
        return []
    commands = (
        ["ruff", "check", "--config", str(ruff_toml), "--output-format", "concise"],
        ["ruff", "format", "--config", str(ruff_toml), "--check"],
    )
    errors = []
    for command in commands:
        result = _run([*command, "."], cwd=dest)
        if result.returncode:
            output = result.stdout + result.stderr
            errors.append(f"{' '.join(command[:2])} failed:\n{output}")
    return errors


@pytest.mark.parametrize("answers", RENDERABLE_ANSWERS, ids=lambda a: a["id"])
def test_python_lint_clean(template_source, tmp_path, answers):
    """Verify the render's Python files pass its own ruff check and ruff format."""
    dest = tmp_path / "out"
    _render(template_source, dest, answers)
    errors = _check_python_lint_clean(dest)
    # S101: `assert` is the normal, expected way to fail a pytest test.
    assert not errors, "\n\n".join(errors)  # noqa: S101


def _task_command_text(task: dict | str) -> str:
    """Flatten one _tasks entry's command into a single searchable string.

    A `command:` value is either a plain string or a list of argv parts (Copier runs
    the latter with shell=False); either way, joining into one string is enough for
    substring checks, without needing to know which form a given task uses.

    Returns:
        The command flattened into one space-joined string.

    """
    command = task.get("command", "") if isinstance(task, dict) else task
    return " ".join(command) if isinstance(command, list) else str(command)


def _check_azdo_pipelines_registered(dest: Path) -> list[str]:
    """Verify every .azurepipelines/*.yml file has a matching az pipelines create task.

    copier.yml.jinja hardcodes one explicit `az pipelines create --yml-path
    .azurepipelines/<file>` _tasks entry per pipeline file; a dynamic loop isn't
    possible in Copier's static _tasks list, so nothing else stops a newly-added
    pipeline file from silently never getting registered.

    Returns:
        One error string per pipeline file missing a matching _tasks entry.

    """
    pipelines_dir = dest / ".azurepipelines"
    copier_yml = dest / "copier.yml"
    if not pipelines_dir.is_dir() or not copier_yml.is_file():
        return []
    pipeline_files = sorted(
        f.name
        for f in pipelines_dir.glob("*.yml")
        if not f.name.startswith("template-")
    )
    data = yaml.safe_load(copier_yml.read_text(encoding="utf-8"))
    task_text = "\n".join(_task_command_text(task) for task in data.get("_tasks", []))
    return [
        f".azurepipelines/{name} has no matching 'az pipelines create --yml-path "
        f".azurepipelines/{name}' entry in _tasks"
        for name in pipeline_files
        if f".azurepipelines/{name}" not in task_text
    ]


@pytest.mark.parametrize("answers", RENDERABLE_ANSWERS, ids=lambda a: a["id"])
def test_azdo_pipelines_registered(template_source, tmp_path, answers):
    """Verify every Azure Pipelines file in the render has a matching _tasks entry."""
    dest = tmp_path / "out"
    _render(template_source, dest, answers)
    errors = _check_azdo_pipelines_registered(dest)
    # S101: `assert` is the normal, expected way to fail a pytest test.
    assert not errors, "\n\n".join(errors)  # noqa: S101


@pytest.mark.parametrize("answers", RENDERABLE_ANSWERS, ids=lambda a: a["id"])
def test_azdo_api_urls_use_project_id(template_source, tmp_path, answers):
    """Verify Azure Pipelines REST calls name the project by ID, not by name.

    Azure DevOps substitutes $(System.TeamProject) unescaped, so a project name with a
    space breaks the URL (curl rejects it outright). The project ID is a GUID, which
    REST routes accept in place of the name.
    """
    dest = tmp_path / "out"
    _render(template_source, dest, answers)
    pipelines = dest / ".azurepipelines"
    offenders = [
        str(path.relative_to(dest))
        for path in sorted(pipelines.rglob("*.yml"))
        if "$(System.TeamProject)/_apis" in path.read_text(encoding="utf-8")
    ]
    assert not offenders, offenders  # noqa: S101


# Files whose pins come from the parent template, in a render or in template/ (where a
# path segment can carry a Jinja gate, which _strip_gates removes before matching).
_PARENT_PINNED_FILE = re.compile(
    r"(^|/)(mise[^/]*\.toml|copier\.yml|\.github/(workflows|actions)/.+\.ya?ml"
    r"|\.azurepipelines/.+\.ya?ml)(\.jinja)?$"
)
_RENOVATE_MARKER = re.compile(r"renovate: datasource=\S+ depName=(\S+)")
_PIP_WITH = re.compile(r"--with ([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?==")
# The [:] keeps lychee from reading the pattern as a URL.
_GIT_WITH = re.compile(r"--with git\+https[:]//github\.com/([^/\s]+/[^@\s\"]+?)\.git@")
_ACTION_USES = re.compile(r"^\s*-?\s*uses:\s*([^./\s][^@\s]*)@", re.MULTILINE)
_PIPELINE_TASK = re.compile(r"^\s*-?\s*task:\s*([A-Za-z0-9_.-]+)@", re.MULTILINE)
_MISE_TABLE = re.compile(r'^(?:tools|tasks\.[\w-]+\.tools)\."?([^"\]]+)"?$')
_MISE_KEY = re.compile(r'^\s*"?([A-Za-z0-9:_./+-]+)"?\s*=\s*"')


def _strip_gates(path: str) -> str:
    """Drop the Jinja gates from a template/ path, such as {% if is_template %}.

    Returns:
        The path as it renders when every gate is true.

    """
    return re.sub(r"\{%.*?%\}", "", path)


def _mise_tool_names(text: str) -> set[str]:
    """Collect the tool names mise's own Renovate manager reads from a mise config.

    Returns:
        Each tool's key, from `[tools]` and a task's `tools` table, and each table name
        such as `tools."pipx:copier"`.

    """
    names = set()
    section = ""
    for line in text.splitlines():
        header = re.match(r"^\[(.+)\]\s*$", line)
        if header:
            section = header[1]
            if table := _MISE_TABLE.match(section):
                names.add(table[1])
            continue
        if section == "tools" or re.fullmatch(r"tasks\.[\w-]+\.tools", section):
            if key := _MISE_KEY.match(line):
                names.add(key[1])
    # A git-sourced pipx tool is left to its custom manager, which names it by repo.
    return {name for name in names if not name.startswith("pipx:git+")}


def _pinned_dependencies(root: Path) -> set[str]:
    """Collect every dependency Renovate finds in a tree's parent-pinned files.

    Returns:
        Each dependency in every name a Renovate manager gives it.

    """
    names = set()
    for path in root.rglob("*"):
        relative = _strip_gates(path.relative_to(root).as_posix())
        if not path.is_file() or not _PARENT_PINNED_FILE.search(relative):
            continue
        text = path.read_text(encoding="utf-8")
        for pattern in (
            _RENOVATE_MARKER,
            _PIP_WITH,
            _GIT_WITH,
            _ACTION_USES,
            _PIPELINE_TASK,
        ):
            names.update(pattern.findall(text))
        if re.search(r"(^|/)mise[^/]*\.toml(\.jinja)?$", relative):
            names.update(_mise_tool_names(text))
    # An action's subdirectory (owner/repo/path) shares its repo's package name.
    return {"/".join(name.split("/")[:2]) for name in names}


def _parent_dependencies_rule(renovate_json: Path) -> dict | None:
    """Find the renovate_parent_dependencies rule in a rendered renovate.json.

    Returns:
        The package rule, or None if the render has none.

    """
    config = json.loads(renovate_json.read_text(encoding="utf-8"))
    return next(
        (
            rule
            for rule in config.get("packageRules", [])
            if "renovate_parent_dependencies" in rule.get("description", "")
        ),
        None,
    )


@pytest.mark.parametrize("answers", RENDERABLE_ANSWERS, ids=lambda a: a["id"])
def test_renovate_parent_dependencies_listed(template_source, tmp_path, answers):
    """Verify the parent-dependencies rule lists every dependency the template pins.

    The rule names each dependency, so a tool added to the template without being added
    to the rule would start opening PRs in projects that answered no. For a Template
    project, template/'s own pins (found by the custom managers) count too. An answer of
    yes renders no rule at all.
    """
    dest = tmp_path / "out"
    _render(template_source, dest, answers)
    rule = _parent_dependencies_rule(dest / "renovate.json")
    if answers.get("renovate_parent_dependencies"):
        # S101: `assert` is the normal, expected way to fail a pytest test.
        assert rule is None, rule  # noqa: S101
        return
    assert rule is not None  # noqa: S101
    pinned = _pinned_dependencies(dest)
    if answers["project_type"] == "Template":
        pinned |= _pinned_dependencies(template_source / "template")
    missing = sorted(pinned - set(rule["matchPackageNames"]), key=str.lower)
    assert not missing, f"add these to renovate.json.jinja's rule: {missing}"  # noqa: S101


@pytest.mark.parametrize(
    "answers",
    [entry for entry in RENDERABLE_ANSWERS if not entry.get("releases", True)],
    ids=lambda a: a["id"],
)
def test_no_release_tooling_without_releases(template_source, tmp_path, answers):
    """Verify a project that doesn't publish releases gets none of the release tooling.

    The release files are gated by name, but Knope, the lifecycle question, and the
    release pipeline also appear inside shared files, each behind its own condition.
    renovate.json's parent-dependencies rule still names Knope's packages, which is
    harmless.
    """
    dest = tmp_path / "out"
    _render(template_source, dest, answers)
    errors = [f"{path} exists" for path in RELEASE_FILES if (dest / path).exists()]
    recorded = yaml.safe_load(
        (dest / ".config" / "copier-answers.yml").read_text(encoding="utf-8")
    )
    if "lifecycle" in recorded:
        errors.append("copier-answers.yml records a lifecycle answer")
    needles = {
        "mise.toml": ("knope", "set-lifecycle", "Release (Auto)"),
        "mise.ci.toml": ("knope",),
        "renovate.json": ("Dependency-Update",),
        "README.md": ("lifecycle",),
    }
    for name, words in needles.items():
        path = dest / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8").lower()
        errors.extend(
            f"{name} mentions {word!r}" for word in words if word.lower() in text
        )
    # S101: `assert` is the normal, expected way to fail a pytest test.
    assert not errors, "\n".join(errors)  # noqa: S101


# The secrets CI reads; a job that reads one through Key Vault has to fetch it first.
_CI_SECRETS = ("APPRISE_URL", "GITHUB_COM_TOKEN", "CODECOV_TOKEN")


def _azdo_jobs(node):
    """Yield every job mapping in a parsed Azure Pipelines file, at any depth.

    Jobs can sit under stages and under `${{ if }}` keys, so this walks the whole tree.

    Yields:
        Each mapping with both `job` and `steps` keys.

    """
    if isinstance(node, dict):
        if "job" in node and "steps" in node:
            yield node
        for value in node.values():
            yield from _azdo_jobs(value)
    elif isinstance(node, list):
        for item in node:
            yield from _azdo_jobs(item)


def _check_github_key_vault(workflows: list[Path]) -> list[str]:
    """Check that GitHub workflows read secrets only from Key Vault, with an OIDC token.

    Returns:
        One error string per workflow or job that's wired wrong.

    """
    errors = []
    for path in workflows:
        text = path.read_text(encoding="utf-8")
        errors.extend(
            f"{path.name} reads secrets.{name} instead of Key Vault"
            for name in _CI_SECRETS
            if f"secrets.{name}" in text
        )
        workflow = yaml.safe_load(text)
        top = workflow.get("permissions") or {}
        for job_id, job in (workflow.get("jobs") or {}).items():
            uses_vault = any(
                step.get("uses") == "./.github/actions/key-vault-secrets"
                for step in job.get("steps") or []
            )
            permissions = job.get("permissions") or top
            if uses_vault and permissions.get("id-token") != "write":
                errors.append(f"{path.name}: job {job_id} lacks id-token: write")
    return errors


def _check_azdo_key_vault(pipelines: list[Path]) -> list[str]:
    """Check that each pipeline job reading a secret fetches it from Key Vault first.

    setup-mise.yml reads GITHUB_COM_TOKEN, so a job that includes it needs that too.

    Returns:
        One error string per job that's wired wrong.

    """
    errors = []
    for path in pipelines:
        for job in _azdo_jobs(yaml.safe_load(path.read_text(encoding="utf-8"))):
            body = yaml.safe_dump(job["steps"])
            needed = {name for name in _CI_SECRETS if f"$({name})" in body}
            if "templates/setup-mise.yml" in body:
                needed.add("GITHUB_COM_TOKEN")
            if not needed:
                continue
            first = job["steps"][0]
            fetched = (first.get("parameters") or {}).get("secrets") or {}
            where = f"{path.name}: job {job['job']}"
            if _AZDO_SETTINGS not in (job.get("variables") or []):
                errors.append(f"{where} doesn't include key-vault-settings.yml")
            if first.get("template") != "templates/key-vault-secrets.yml":
                errors.append(f"{where} doesn't start with Key Vault")
            elif missing := sorted(needed - set(fetched)):
                errors.append(f"{where} doesn't fetch {missing}")
            errors.extend(
                f"{where} reads {name} from {value!r}"
                for name, value in fetched.items()
                if value != _vault_name_expression(name)
            )
    return errors


_AZDO_SETTINGS = {"template": "templates/key-vault-settings.yml"}
_GITHUB_SETTINGS = Path(".github", "actions", "key-vault-settings", "action.yml")
_AZDO_SETTINGS_PATH = Path(".azurepipelines", "templates", "key-vault-settings.yml")


def _vault_name_expression(name: str) -> str:
    """Return the expression a pipeline job uses for a secret's name in the vault.

    Returns:
        The settings file's override, falling back to the name with hyphens.

    """
    default = name.replace("_", "-")
    return f"${{{{ coalesce(variables.KEY_VAULT_SECRET_{name}, '{default}') }}}}"


def _fetched_secrets(dest: Path) -> set[str]:
    """Return every secret name a workflow or pipeline asks Key Vault for.

    Returns:
        The CI names, such as APPRISE_URL.

    """
    names = set()
    for path in (dest / ".github" / "workflows").glob("*.yml"):
        for job in (yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]).values():
            for step in job.get("steps") or []:
                if step.get("uses") == "./.github/actions/key-vault-secrets":
                    names.update(step["with"]["secrets"].split())
    for path in (dest / ".azurepipelines").glob("*.yml"):
        for job in _azdo_jobs(yaml.safe_load(path.read_text(encoding="utf-8"))):
            parameters = job["steps"][0].get("parameters") or {}
            names.update(parameters.get("secrets") or {})
    return names


def _check_key_vault_settings(dest: Path) -> list[str]:
    """Check that the settings file maps each secret CI fetches to its default name.

    Returns:
        One error string per missing or wrong entry.

    """
    azdo = (dest / ".azurepipelines").exists()
    path = dest / (_AZDO_SETTINGS_PATH if azdo else _GITHUB_SETTINGS)
    if not path.exists():
        return [f"{path} is missing"]
    settings = yaml.safe_load(path.read_text(encoding="utf-8"))
    if azdo:
        names = {
            key.removeprefix("KEY_VAULT_SECRET_"): value
            for key, value in settings["variables"].items()
        }
    else:
        lines = settings["outputs"]["secret-names"]["value"].splitlines()
        names = dict(line.split("=", 1) for line in lines)
    return [
        f"{path.name} doesn't map {name} to {name.replace('_', '-')}"
        for name in sorted(_fetched_secrets(dest))
        if names.get(name) != name.replace("_", "-")
    ]


def _check_key_vault_wiring(dest: Path, *, key_vault: bool) -> list[str]:
    """Check that each job reading a secret fetches it from Key Vault, or none does.

    Returns:
        One error string per job or file that's wired wrong.

    """
    workflows = sorted((dest / ".github" / "workflows").glob("*.yml"))
    pipelines = sorted((dest / ".azurepipelines").glob("*.yml"))
    if key_vault:
        return (
            _check_github_key_vault(workflows)
            + _check_azdo_key_vault(pipelines)
            + _check_key_vault_settings(dest)
        )
    vault_files = [
        dest / _GITHUB_SETTINGS,
        dest / _AZDO_SETTINGS_PATH,
        dest / ".github" / "actions" / "key-vault-secrets" / "action.yml",
        dest / ".azurepipelines" / "templates" / "key-vault-secrets.yml",
    ]
    errors = [f"{path} exists" for path in vault_files if path.exists()]
    errors.extend(
        f"{path.name} reads Key Vault"
        for path in [*workflows, *pipelines]
        if "key-vault-secrets" in path.read_text(encoding="utf-8")
    )
    return errors


@pytest.mark.parametrize("answers", RENDERABLE_ANSWERS, ids=lambda a: a["id"])
def test_key_vault_wiring(template_source, tmp_path, answers):
    """Verify each job that reads a secret fetches it from Key Vault, or none does."""
    dest = tmp_path / "out"
    _render(template_source, dest, answers)
    key_vault = answers.get("secrets_store") == "Azure Key Vault"
    errors = _check_key_vault_wiring(dest, key_vault=key_vault)
    # S101: `assert` is the normal, expected way to fail a pytest test.
    assert not errors, "\n".join(errors)  # noqa: S101
