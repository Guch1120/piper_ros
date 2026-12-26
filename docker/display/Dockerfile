# コチャカ仮想ディスプレイ。server (NUC) と client (Alienware) で同じ Xpra の版を使う。
# 更新するとき: XPRA_VERSION を変えて両方の PC で build し直す。
FROM ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd AS base
ARG XPRA_VERSION=7.0-r0-1
ARG UID=1000
ARG GID=1000
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 TZ=Asia/Tokyo
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl tini tzdata \
 && curl -fsSL https://xpra.org/xpra.asc -o /usr/share/keyrings/xpra.asc \
 && printf 'Types: deb\nURIs: https://xpra.org/lts\nSuites: resolute\nComponents: main\nSigned-By: /usr/share/keyrings/xpra.asc\n' \
      > /etc/apt/sources.list.d/xpra-lts.sources \
 && apt-get update && apt-get install -y --no-install-recommends \
      xpra-common=$XPRA_VERSION xpra-codecs=$XPRA_VERSION xpra-x11=$XPRA_VERSION \
      xauth x11-xserver-utils
RUN userdel -r ubuntu 2>/dev/null; groupadd -g "$GID" display && useradd -m -u "$UID" -g "$GID" display

FROM base AS client
ARG XPRA_VERSION=7.0-r0-1
RUN apt-get install -y --no-install-recommends \
      xpra-client=$XPRA_VERSION xpra-client-gtk3=$XPRA_VERSION fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/*
USER display
WORKDIR /home/display
ENTRYPOINT ["tini", "-g", "--"]

FROM base AS server
ARG XPRA_VERSION=7.0-r0-1
RUN apt-get install -y --no-install-recommends \
      xpra-server=$XPRA_VERSION xvfb iproute2 procps \
      x11-utils x11-apps mesa-utils libgl1-mesa-dri dbus-x11 \
      xfce4-session xfce4-panel xfdesktop4 xfwm4 xfce4-settings \
      fonts-noto-cjk fonts-ubuntu ubuntu-wallpapers yaru-theme-gtk yaru-theme-icon \
 && rm -rf /var/lib/apt/lists/*
# 見た目を Ubuntu に寄せる。GNOME 50 は Wayland 専用で Xpra (X11) では動かないため、XFCE にテーマを当てる
COPY xfce/ /etc/xdg/xfce4/xfconf/xfce-perchannel-xml/
RUN cp /etc/xdg/xfce4/xfconf/xfce-perchannel-xml/xfce4-panel.xml /etc/xdg/xfce4/panel/default.xml \
 && sed -i -e '/"ThemeName"/s/value="[^"]*"/value="Yaru"/' -e '/"IconThemeName"/s/value="[^"]*"/value="Yaru"/' \
      -e '/"CursorThemeName"/s/value="[^"]*"/value="Yaru"/' -e '/"FontName"/s/value="[^"]*"/value="Ubuntu 11"/' \
      /etc/xdg/xfce4/xfconf/xfce-perchannel-xml/xsettings.xml \
 && mkdir -p /usr/share/xfce4/backdrops \
 && ln -sf /usr/share/backgrounds/warty-final-ubuntu.png /usr/share/xfce4/backdrops/xubuntu-wallpaper.png
# 端末はコンテナ内に置かず、NUC ホストの Terminator を開かせる
COPY host-terminal /usr/local/bin/host-terminal
RUN chmod 755 /usr/local/bin/host-terminal \
 && update-alternatives --install /usr/bin/x-terminal-emulator x-terminal-emulator /usr/local/bin/host-terminal 100
COPY entrypoint.bash /usr/local/bin/display-entrypoint
USER display
WORKDIR /home/display
ENTRYPOINT ["tini", "-g", "--", "bash", "/usr/local/bin/display-entrypoint"]
