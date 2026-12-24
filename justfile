# A convenience shim over ft: every recipe is one ft call, and the behavior,
# help, and tests live in ft.
set shell := ["zsh", "-eu", "-o", "pipefail", "-c"]

ft := 'env UV_CACHE_DIR="${TMPDIR:-/tmp}/dev-container-fortress-uv-cache" uv run --project ./ft ft'

default:
	@just --list

# Build one disposable test image.
test-build target="ubuntu":
	{{ft}} container build "{{target}}"

# Start one test container.
test-up target="ubuntu":
	{{ft}} container up "{{target}}"

# Check the shell and toolchain in one test container.
test-validate target="ubuntu":
	{{ft}} container validate "{{target}}"

# Show the test containers.
test-status target="all":
	{{ft}} container status "{{target}}"

# Show one test container's logs.
test-logs target="ubuntu":
	{{ft}} container logs "{{target}}"

# Run a command in one test container.
test-exec target="ubuntu" *args:
	{{ft}} container exec "{{target}}" {{args}}

# Open a shell in one test container.
test-shell target="ubuntu":
	{{ft}} container shell "{{target}}"

# Stop one test container.
test-down target="ubuntu":
	{{ft}} container down "{{target}}"

# Remove one test container and its image.
test-reset target="ubuntu":
	{{ft}} container reset "{{target}}"

# Create the managed SSH key for one test container.
test-ssh-key target="ubuntu":
	{{ft}} host ssh-key "dev-fortress-{{target}}"

# Open an SSH session on one test container.
test-ssh target="ubuntu":
	{{ft}} host ssh "dev-fortress-{{target}}"

# Check SSH access to one test container.
test-ssh-probe target="ubuntu":
	{{ft}} host doctor "dev-fortress-{{target}}" --probe
