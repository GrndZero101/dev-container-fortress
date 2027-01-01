ARG UV_DISTROLESS_IMAGE=ghcr.io/astral-sh/uv:latest
ARG CORPORATE_CA_CERT_DIR=""
ARG SHELL_CONFIG_SOURCE="github"
ARG SHELL_CONFIG_REPO_URL="https://github.com/GrndZero101/shell-config.git"
ARG SHELL_CONFIG_BRANCH="main"
ARG SHELL_CONFIG_LOCAL_DIR=""
ARG SHELL_CONFIG_PROFILE_DEFAULT="zsh-tll-citadel-dev-fortress"
ARG SHELL_CONFIG_INSTALL_ZINIT="1"

FROM ${UV_DISTROLESS_IMAGE} AS uv-distroless

FROM alpine:3.22 AS alpine-runtime

ARG USERNAME=vscode
ARG USER_UID=1000
ARG USER_GID=1000
ARG CORPORATE_CA_CERT_DIR=""
ARG SHELL_CONFIG_SOURCE="github"
ARG SHELL_CONFIG_REPO_URL="https://github.com/GrndZero101/shell-config.git"
ARG SHELL_CONFIG_BRANCH="main"
ARG SHELL_CONFIG_LOCAL_DIR=""
ARG SHELL_CONFIG_PROFILE_DEFAULT="zsh-tll-citadel-dev-fortress"
ARG SHELL_CONFIG_INSTALL_ZINIT="1"

RUN apk add --no-cache \
    bash \
    ca-certificates \
    openssl \
    curl \
    fzf \
    git \
    gzip \
    libgcc \
    libstdc++ \
    openssh-server \
    neovim \
    python3 \
    ripgrep \
    rsync \
    sudo \
    tar \
    tmux \
    unzip \
    zsh \
    zsh-vcs

RUN cat > /etc/profile.d/10-dev-container-fortress-path.sh <<'EOF' \
  && chmod 0644 /etc/profile.d/10-dev-container-fortress-path.sh
case ":${PATH}:" in
  *":${XDG_BIN_HOME:-$HOME/.local/bin}:"*) ;;
  *) export PATH="${XDG_BIN_HOME:-$HOME/.local/bin}:${PATH}" ;;
esac

case ":${PATH}:" in
  *":$HOME/bin:"*) ;;
  *) export PATH="$HOME/bin:${PATH}" ;;
esac
EOF

COPY --from=uv-distroless /uv /uvx /usr/local/bin/
COPY containers/common/install-corporate-ca.sh /usr/local/bin/install-corporate-ca
COPY containers/common/install-shell-config.sh /usr/local/bin/install-shell-config
COPY containers/common/start-test-target.sh /usr/local/bin/start-test-target
COPY containers/common/ensure-claude-code.sh /usr/local/bin/ft-ensure-claude-code
COPY --chmod=0755 containers/common/ft-host-browser-open.sh /usr/local/bin/ft-host-browser-open

RUN if getent group ${USERNAME} >/dev/null 2>&1; then \
      delgroup ${USERNAME}; \
    fi \
  && if getent group ${USER_GID} >/dev/null 2>&1; then \
      delgroup "$(getent group ${USER_GID} | cut -d: -f1)"; \
    fi \
  && addgroup -g ${USER_GID} ${USERNAME} \
  && if id -u ${USERNAME} >/dev/null 2>&1; then \
      deluser ${USERNAME}; \
    fi \
  && if getent passwd ${USER_UID} >/dev/null 2>&1; then \
      deluser "$(getent passwd ${USER_UID} | cut -d: -f1)"; \
    fi \
  && adduser -D -u ${USER_UID} -G ${USERNAME} -s /bin/zsh ${USERNAME} \
  && install -d -o ${USER_UID} -g ${USER_GID} /home/${USERNAME}/.local \
  && install -d -o ${USER_UID} -g ${USER_GID} /home/${USERNAME}/.local/bin \
  && install -d -o ${USER_UID} -g ${USER_GID} /home/${USERNAME}/.local/share \
  && install -d -o ${USER_UID} -g ${USER_GID} /home/${USERNAME}/.local/share/dev-container-fortress \
  && install -d -o ${USER_UID} -g ${USER_GID} /home/${USERNAME}/.local/share/zoxide \
  && install -d -o ${USER_UID} -g ${USER_GID} /home/${USERNAME}/.local/share/atuin \
  && install -d -o ${USER_UID} -g ${USER_GID} /home/${USERNAME}/.local/share/claude \
  && install -d -o ${USER_UID} -g ${USER_GID} /home/${USERNAME}/.claude \
  && install -d -o ${USER_UID} -g ${USER_GID} /home/${USERNAME}/.local/state \
  && install -d -o ${USER_UID} -g ${USER_GID} /home/${USERNAME}/.cache \
  && install -d -o ${USER_UID} -g ${USER_GID} /home/${USERNAME}/.config \
  && printf '%s\n' '# Managed by dev-container-fortress.' > /home/${USERNAME}/.zshenv \
  && printf '%s\n' '# Managed by dev-container-fortress.' > /home/${USERNAME}/.zshrc \
  && chown ${USER_UID}:${USER_GID} /home/${USERNAME}/.zshenv /home/${USERNAME}/.zshrc \
  && chown -R ${USER_UID}:${USER_GID} /home/${USERNAME}/.local /home/${USERNAME}/.cache /home/${USERNAME}/.config \
  && echo "${USERNAME} ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/90-${USERNAME} \
  && chmod 0440 /etc/sudoers.d/90-${USERNAME}

RUN chmod 0755 /usr/local/bin/install-corporate-ca /usr/local/bin/install-shell-config /usr/local/bin/start-test-target /usr/local/bin/ft-ensure-claude-code
RUN --mount=type=bind,source=.,target=/tmp/build-context,readonly \
    /usr/local/bin/install-corporate-ca /tmp/build-context "${CORPORATE_CA_CERT_DIR}"

ENV HOME=/home/${USERNAME}
ENV XDG_CACHE_HOME=${HOME}/.cache
ENV XDG_DATA_HOME=${HOME}/.local/share
ENV XDG_CONFIG_HOME=${HOME}/.config
ENV XDG_STATE_HOME=${HOME}/.local/state
# Mounted checkouts are shared with the host, so keep the container's project
# environment beside the host .venv instead of overwriting it. uv resolves
# this relative path per project root, and the directory ignores itself.
ENV UV_PROJECT_ENVIRONMENT=.venv-container
ENV PATH=${HOME}/.local/bin:${PATH}
ENV SHELL_CONFIG_PROFILE=${SHELL_CONFIG_PROFILE_DEFAULT}
# Claude Code's bundled ripgrep is a glibc build, so use Alpine's ripgrep.
ENV USE_BUILTIN_RIPGREP=0

WORKDIR ${HOME}

COPY --chown=${USER_UID}:${USER_GID} ft ${XDG_DATA_HOME}/dev-container-fortress/ft
COPY --chown=${USER_UID}:${USER_GID} .python-version ${XDG_DATA_HOME}/dev-container-fortress/.python-version

USER ${USERNAME}

RUN --mount=type=bind,source=.,target=/tmp/build-context,readonly \
    /usr/local/bin/install-shell-config /tmp/build-context
RUN curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
# The repo-root .python-version is the one Python pin for Dev Fortress code.
# The links make it the plain python3 as well, ahead of the distro's and of the one
# Homebrew installs as a dependency. uv's own --default flag is still experimental.
RUN version="$(cat ${XDG_DATA_HOME}/dev-container-fortress/.python-version)" \
  && uv python install "${version}" \
  && ln -s "$(uv python find --managed-python "${version}")" ${HOME}/.local/bin/python3 \
  && ln -s python3 ${HOME}/.local/bin/python
RUN uv tool install --python "$(cat ${XDG_DATA_HOME}/dev-container-fortress/.python-version)" \
    ${XDG_DATA_HOME}/dev-container-fortress/ft
RUN ft completion install zsh
RUN --mount=type=cache,target=/home/vscode/.cache/dev-container-fortress/tools,uid=1000,gid=1000 \
    ft install \
    --manifest ${XDG_DATA_HOME}/dev-container-fortress/ft/tools/tools.toml \
    --target alpine

RUN uv --version \
  && test -f ${XDG_DATA_HOME}/dev-container-fortress/completions/zsh/_ft \
  && ft plan --manifest ${XDG_DATA_HOME}/dev-container-fortress/ft/tools/tools.toml --target alpine --use-manifest-version \
  && tenv --version \
  && starship --version \
  && zoxide --version \
  && atuin --version \
  && nvim --version \
  && rg --version \
  && fzf --version
