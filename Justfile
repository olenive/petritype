# Everything to run before a release is `just check`. Each recipe also runs on its own.

# List the recipes
default:
    @{{just_executable()}} --list

# Everything to run before a release, in order: lint, typecheck, test, notebooks, gallery, build
check: lint typecheck test notebooks gallery build

# Lint with ruff
lint:
    uv run --extra dev ruff check petritype tests examples scripts

# Type-check user-style code against the public API with pyright (tests/typecheck)
typecheck:
    uv run --extra dev pyright

# The unit suite, then once more with every net checking what it keeps
test:
    uv run --extra dev --extra examples pytest -q
    uv run --extra dev --extra examples pytest -q --check-kept-answers

# The unit suite twice more, transition functions on threads held back, then the calls that look at them: finds a test that races (slow)
test-races:
    uv run --extra dev --extra examples pytest -q --hold-back=functions --deselect tests/test_a_small_net_runs_within_a_budget_of_python_calls.py
    uv run --extra dev --extra examples pytest -q --hold-back=calls --deselect tests/test_a_small_net_runs_within_a_budget_of_python_calls.py

# Property-based tests alone, using the default deterministic ci profile
test-properties:
    uv run --extra dev --extra examples pytest -m property -q

# Deep property-based fuzzing (1000 randomized examples per property)
test-properties-deep:
    HYPOTHESIS_PROFILE=deep uv run --extra dev --extra examples pytest -m property -q

# The notebook suite, the marimo example notebooks (slow)
notebooks:
    uv run --extra dev --extra examples pytest -m notebooks -q

# The notebook gallery, opened in the browser: look at every net
gallery:
    MPLBACKEND=Agg uv run --extra examples python tests/render_notebook_gallery.py --open

# A build of the wheel and sdist into dist/
build:
    uv build

# What one firing of a small net costs, by case: a report, which no gate runs (slow). Options: --help
bench *ARGS:
    INVOCATION_DIRECTORY="{{invocation_directory()}}" uv run python scripts/firing_benchmark.py {{ARGS}}

# What holding nets still costs one step, for five nets: a report, which no gate runs. Options: --help
bench-holds *ARGS:
    uv run python scripts/holds_benchmark.py {{ARGS}}

# Report on free space, build folders and dependencies; deletes nothing
housekeeping *FLAGS:
    @python3 scripts/housekeeping.py check --free-limit-gb 50 --python-limit-gb 2 {{FLAGS}}
