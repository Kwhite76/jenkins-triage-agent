"""Everything in this project must be documented. This fails when something is not.

Python follows the Args / Returns / Raises style, Groovy uses Groovydoc, and
JSON, which can't hold comments, is described in a README beside it.
"""

import ast
import json
import re

import pytest
import yaml

from triage.notify.__main__ import main as notify
from triage.run import ROOT

# Folders that hold Python code.
FOLDERS = ("triage", "evals", "tests", "local", ".claude")
# Every Python file.
PYTHON = sorted(p for folder in FOLDERS for p in (ROOT / folder).rglob("*.py"))
# Every Groovy file.
GROOVY = [
    ROOT / "vars" / "triageFailure.groovy",
    ROOT / "tests" / "groovy" / "harness.groovy",
    ROOT / "tests" / "groovy" / "pipeline.groovy",
    ROOT / "Jenkinsfile",
    ROOT / "local" / "jenkins" / "init.groovy",
]
# Every page that people read.
PAGES = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md")), *ROOT.glob("*/README.md")]


def name_of(path):
    """Name a file in test output.

    Args:
        path: the file

    Returns:
        Its path inside the repo.
    """
    return str(path.relative_to(ROOT))


def definitions(tree, prefix=""):
    """Find every class and function, however deeply nested.

    Args:
        tree: where to look
        prefix: the name of the enclosing definition, with a dot

    Yields:
        (full name, node) pairs.
    """
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            yield prefix + node.name, node
            yield from definitions(node, f"{prefix}{node.name}.")
        else:
            yield from definitions(node, prefix)


def own_nodes(function):
    """Walk a function's body without entering functions inside it.

    Args:
        function: the function

    Yields:
        Each node.
    """
    waiting = list(function.body)
    while waiting:
        node = waiting.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            waiting += ast.iter_child_nodes(node)


def gaps(name, node):
    """List what a definition's docstring leaves out.

    Args:
        name: full name, for the message
        node: the class or function

    Returns:
        One message for each gap.
    """
    doc = ast.get_docstring(node)
    if not doc:
        return [f"{name}: no docstring"]
    # A test's name and summary say it all, because only pytest calls it.
    if isinstance(node, ast.ClassDef) or node.name.startswith("test_"):
        return []
    found = []
    signature = node.args
    params = [*signature.posonlyargs, *signature.args, *signature.kwonlyargs]
    params += [p for p in (signature.vararg, signature.kwarg) if p]
    for param in params:
        if param.arg not in ("self", "cls") and not re.search(rf"^    {param.arg}: \S", doc, re.MULTILINE):
            found.append(f"{name}: argument {param.arg} is not described")
    body = list(own_nodes(node))
    if any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in body):
        if "Yields:" not in doc:
            found.append(f"{name}: no Yields section")
    elif any(isinstance(n, ast.Return) and n.value for n in body) and "Returns:" not in doc:
        found.append(f"{name}: no Returns section")
    if any(isinstance(n, ast.Raise) and n.exc for n in body) and "Raises:" not in doc:
        found.append(f"{name}: no Raises section")
    return found


@pytest.mark.parametrize("path", PYTHON, ids=name_of)
def test_python_is_documented(path):
    """Every module, class and function says what it does, takes, returns and raises."""
    tree = ast.parse(path.read_text())
    found = [] if ast.get_docstring(tree) else ["the module has no docstring"]
    for name, node in definitions(tree):
        found += gaps(name, node)
    assert not found, "\n".join(found)


@pytest.mark.parametrize("path", PYTHON, ids=name_of)
def test_constants_are_explained(path):
    """Every module-level constant has a comment above it."""
    text = path.read_text()
    lines = text.splitlines()
    missing = []
    for node in ast.parse(text).body:
        targets = node.targets if isinstance(node, ast.Assign) else []
        names = [n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)]
        if any(n.strip("_").isupper() for n in names) and not lines[node.lineno - 2].startswith("#"):
            missing.append(names[0])
    assert not missing


@pytest.mark.parametrize("path", GROOVY, ids=name_of)
def test_groovy_is_documented(path):
    """Every Groovy file and method has Groovydoc that covers its parameters and result."""
    text = path.read_text()
    assert text.startswith("/**"), "the file has no description"
    methods = re.finditer(r"^(?:private )?(def|void|\w+) (\w+)\(([^)]*)\) \{$", text, re.MULTILINE)
    for kind, name, params in (m.groups() for m in methods):
        doc = re.search(rf"/\*\*((?:(?!\*/).)*)\*/\n(?:private )?{kind} {name}\(", text, re.DOTALL)
        assert doc, f"{name} has no Groovydoc"
        for param in filter(None, params.split(",")):
            word = param.split("=")[0].split()[-1]
            assert f"@param {word} " in doc.group(1), f"{name}: {word} is not described"
        assert kind == "void" or "@return" in doc.group(1), f"{name}: no @return"


def test_javascript_is_documented():
    """Each JavaScript file and function says what it does, takes and returns."""
    for path in [*(ROOT / ".claude" / "hooks").glob("*.mjs"), *(ROOT / ".github" / "scripts").glob("*.mjs")]:
        text = path.read_text()
        assert text.startswith("/**"), f"{path.name} has no description"
        for name, params in re.findall(r"^(?:export )?function (\w+)\(([^)]*)\)", text, re.MULTILINE):
            doc = re.search(rf"/\*\*((?:(?!\*/).)*)\*/\n(?:export )?function {name}\(", text, re.DOTALL)
            assert doc and "@returns" in doc.group(1), f"{name} has no JSDoc"
            for param in filter(None, params.split(", ")):
                assert re.search(rf"@param \S+ {param} ", doc.group(1)), f"{name}: {param} is not described"


def test_the_automatic_test_run_is_locked_down():
    """It can only read, uses no secret, and pins other people's code to a commit."""
    text = (ROOT / ".github" / "workflows" / "tests.yml").read_text()
    assert "# Layer:" in text.splitlines()[0]
    assert "permissions:\n  contents: read\n" in text and "secrets." not in text
    uses = re.findall(r"uses: (\S+)", text)
    assert uses and all(re.fullmatch(r"[\w/-]+@[0-9a-f]{40}", action) for action in uses)


def test_the_plan_check_is_locked_down():
    """It reads the code of pull requests, so it can't write, has no secret and is never given a title."""
    path = ROOT / ".github" / "workflows" / "openspec.yml"
    text = path.read_text()
    assert "# Layer:" in text.splitlines()[0]
    flow = yaml.safe_load(text)
    # YAML reads the key "on" as True.
    assert {"push", "pull_request"} <= set(flow[True]) and "pull_request_target" not in flow[True]
    assert flow[True]["push"] == {"branches": ["**"]}, "tags have no start commit"
    assert "concurrency" not in flow, "a newer push must not cancel the check of an older one"
    assert flow["permissions"] == {"contents": "read"} and "secrets." not in text
    steps = flow["jobs"]["plans"]["steps"]
    assert steps[0]["with"]["fetch-depth"] == 0 and steps[0]["with"]["persist-credentials"] is False
    for step in steps:
        assert re.fullmatch(r"[\w/-]+@[0-9a-f]{40}", step.get("uses", "a@" + "0" * 40))
        assert "${{" not in step.get("run", ""), "values go in env, never into a command"
    assert any("check-plan.mjs" in step.get("run", "") for step in steps)
    assert any("validate --all --strict" in step.get("run", "") for step in steps)


def test_the_automatic_scoring_is_locked_down():
    """The job with the Claude login can't change the repo, and the job that can has no login."""
    path = ROOT / ".github" / "workflows" / "scores.yml"
    assert "# Layer:" in path.read_text().splitlines()[0]
    flow = yaml.safe_load(path.read_text())
    score, save = flow["jobs"]["score"], flow["jobs"]["save"]
    assert flow["permissions"] == {"contents": "read"} and "permissions" not in score
    assert save["permissions"] == {"contents": "write"}
    assert "secrets." in str(score) and "secrets." not in str(save) and "docker" not in str(save)
    assert flow["concurrency"]["cancel-in-progress"] is False
    for job in (score, save):
        for step in job["steps"]:
            assert re.fullmatch(r"[\w/-]+@[0-9a-f]{40}", step.get("uses", "a@" + "0" * 40))
            assert "${{" not in step.get("run", ""), "values go in env, never into a command"
    assert score["steps"][0]["with"]["persist-credentials"] is False
    # Nothing that costs money comes before the check and the tests.
    paid = [index for index, step in enumerate(score["steps"]) if "--due" in step.get("run", "")]
    tests = [index for index, step in enumerate(score["steps"]) if "pytest" in step.get("run", "")]
    assert len(paid) == 1 and tests[0] < paid[0]
    for step in score["steps"][2:]:
        assert "steps.check.outputs.due == 'true'" in step["if"], step["name"]


def test_jenkinsfile_stages_are_documented():
    """The Jenkinsfile has a header, and a comment above every stage."""
    lines = (ROOT / "Jenkinsfile").read_text().splitlines()
    assert lines[0].startswith("/**")
    for index, line in enumerate(lines):
        if line.strip().startswith("stage("):
            assert lines[index - 1].strip().endswith("*/"), line.strip()


def keys(value, prefix=""):
    """List the setting names in a JSON value.

    Args:
        value: any JSON value
        prefix: the path so far, with a dot

    Yields:
        Dotted paths, such as claude.model.
    """
    if isinstance(value, dict):
        for key, inner in value.items():
            yield prefix + key
            yield from keys(inner, f"{prefix}{key}.")


def test_settings_are_documented():
    """Every setting in triage.json, and every config file, is in config/README.md."""
    text = (ROOT / "config" / "README.md").read_text()
    settings = json.loads((ROOT / "config" / "triage.json").read_text())
    # Target names are the user's own, so they are described once as <name>.
    settings["notify"]["targets"] = {"<name>": next(iter(settings["notify"]["targets"].values()))}
    # So are the repos.
    settings["autofix"]["test_jobs"] = list(settings["autofix"]["test_jobs"])
    missing = [key for key in keys(settings) if f"`{key}`" not in text]
    missing += [p.name for p in (ROOT / "config").glob("*.json") if f"`{p.name}`" not in text]
    assert not missing


def test_schema_fields_are_documented():
    """Every field the agent returns has a description, which the agent also reads."""

    def check(schema, path):
        """Look at one level of the schema, then go deeper.

        Args:
            schema: the schema of one value
            path: its name

        Yields:
            The name of each field without a description.
        """
        for name, field in schema.get("properties", {}).items():
            if not field.get("description"):
                yield f"{path}{name}"
            yield from check(field.get("items", field), f"{path}{name}.")

    for path in (ROOT / "config").glob("*.schema.json"):
        assert not list(check(json.loads(path.read_text()), f"{path.name} ")), path.name


def anchors(path):
    """List what a link can jump to in a page.

    Args:
        path: a Markdown file

    Returns:
        The anchor of each heading, as GitHub makes them.
    """
    text = re.sub(r"```.*?```", "", path.read_text(), flags=re.DOTALL)
    headings = re.findall(r"^#+ (.+)$", text, re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-") for h in headings}


def test_every_part_is_listed():
    """docs/DEVELOPMENT.md names every code, agent and config file."""
    text = (ROOT / "docs" / "DEVELOPMENT.md").read_text()
    skip = {"tests", "demo-repo", "demo-bug"}
    code = [p for p in PYTHON if p.name != "__init__.py" and not skip & set(p.relative_to(ROOT).parts)]
    code += [p for p in (ROOT / "local").glob("*") if p.is_file() and p.name != "__init__.py"]
    code += [p for p in (ROOT / "local" / "jenkins").glob("*") if p.is_file() and p.name != "__init__.py"]
    # OpenSpec's own skills are listed as one, because it adds and renames them.
    code += [p for p in (ROOT / ".claude").rglob("*.md") if "openspec" not in str(p.relative_to(ROOT))]
    code += [*(ROOT / "config").glob("*.json"), ROOT / ".claude" / "settings.json"]
    code += [*(ROOT / ".claude" / "hooks").glob("*.mjs"), *(ROOT / ".github").rglob("*.yml")]
    code += [ROOT / "Jenkinsfile", ROOT / "CLAUDE.md", GROOVY[0]]
    assert not [name_of(p) for p in code if name_of(p) not in text]


@pytest.mark.parametrize("path", PAGES, ids=name_of)
def test_links_and_images_exist(path):
    """Each link in a page leads to a file and a heading that are there."""
    text = path.read_text()
    links = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'src="([^"]+)"', text)
    for link in (link for link in links if not re.match(r"https?:", link)):
        name, _, anchor = link.partition("#")
        target = (path.parent / name).resolve() if name else path
        assert target.exists(), link
        assert not anchor or anchor in anchors(target), link


def test_every_page_can_be_found():
    """The README links to each page in docs, apart from the pictures and example files."""
    text = (ROOT / "README.md").read_text()
    assert not [page.name for page in (ROOT / "docs").glob("*.md") if f"(docs/{page.name})" not in text]
    assert len(text.split()) < 1700, "details belong in docs"


def test_the_examples_are_still_what_this_code_makes(monkeypatch, tmp_path, capsys):
    """The example files pass today's checks and make every message for every platform."""
    folder = ROOT / "docs" / "examples"
    example = json.loads((folder / "result.json").read_text())
    context = example["context"]
    monkeypatch.setenv("JENKINS_URL", context["build_url"].split("job/")[0])
    monkeypatch.delenv("TRIAGE_TARGETS", raising=False)
    argv = ["--job", context["job"], "--build", str(context["build"]), "--repo", context["repo"]]
    argv += ["--result", str(folder / "result.json"), "--dry-run", str(tmp_path)]
    for extra, title in (
        (["--fix", "none.json"], "Build failed"),
        (["--fix", str(folder / "fix.json")], "Fix proposed"),
        (["--fix", str(folder / "fix.json"), "--outcome"], "Fix merged"),
    ):
        assert notify([*argv, *extra]) == 0, capsys.readouterr().err
        made = [path.read_text() for path in tmp_path.iterdir()]
        assert len(made) == 3 and all(title in text and "PR #7" in text for text in made)


def test_every_step_shows_its_layer():
    """Each step has its own colored banner, and it matches the summary table."""
    text = (ROOT / "docs" / "STEPS.md").read_text()
    table = dict(re.findall(r"^\| \[(\d+)\]\(#step-\S+\) \| \S+ (\w+) \|", text, re.MULTILINE))
    banner = r'<img src="images/(\w+)\.svg"[^>]*>\n\n## '
    steps = dict((n, layer) for layer, n in re.findall(banner + r"Step (\d+):", text))
    assert len(steps) == text.count("\n## Step ") == 22
    assert steps == {number: layer.lower() for number, layer in table.items()}
    setup = (ROOT / "docs" / "SETUP.md").read_text()
    assert len(re.findall(banner + "Setup", setup)) == setup.count("\n## Setup ") > 0


@pytest.mark.parametrize("path", sorted((ROOT / "local").glob("*.ps1")), ids=name_of)
def test_powershell_is_documented(path):
    """Each script and function has help that covers its parameters."""
    script = path.read_text()
    assert script.isascii(), "Windows PowerShell 5.1 misreads other characters"
    assert script.startswith("<#\n.SYNOPSIS")
    header = re.search(r"^param\(\n(.*?)^\)", script, re.MULTILINE | re.DOTALL)
    for name in re.findall(r"\]\$(\w+)", header.group(1) if header else ""):
        assert f".PARAMETER {name}\n" in script, f"{name} is not described"
    for name, body in re.findall(r"^function ([\w-]+) \{\n(.*?)^\}", script, re.MULTILINE | re.DOTALL):
        assert body.startswith("    <#\n    .SYNOPSIS\n"), f"{name} has no help"
        params = re.search(r"param\((.*)\)\n", body)
        for param in re.findall(r"\]\$(\w+)", params.group(1) if params else ""):
            assert f".PARAMETER {param}\n" in body, f"{name}: {param} is not described"


def test_container_files_name_their_layer():
    """Dockerfiles, the agent's start script and the YAML files say what they are for."""
    files = [p for p in (ROOT / "local").rglob("*") if p.suffix in (".yaml", ".sh") or "Dockerfile" in p.name]
    assert len(files) == 6
    for path in files:
        assert "# Layer:" in "\n".join(path.read_text().splitlines()[:3]), name_of(path)


def test_the_login_is_kept_outside_the_repo():
    """The setup script saves the Claude login where Git and the agent can't reach it."""
    script = (ROOT / "local" / "setup.ps1").read_text()
    assert "$EnvFile = Join-Path $env:LOCALAPPDATA" in script
