# コチャカ仮想ディスプレイ。server (NUC) と client (Alienware) で同じ Xpra の版を使う。
#
# Xpra 7.0.3 は脆弱性の修正版だが、公式の apt には 7.0 までしかない (2026-12-26 時点) ため、
# 公式の署名を確認したソースから、公式の Debian 用手順でパッケージを作る。
# 更新するとき: https://xpra.org/src/ の署名 (.gpg) を確認し、XPRA_VERSION と XPRA_SHA256 を変える。
# イメージのタグ (compose.server.yml と scripts/connect-display.bash) も合わせる。
ARG UBUNTU=ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd

FROM $UBUNTU AS xpra-build
ARG XPRA_VERSION=7.0.3
ARG XPRA_SHA256=2b286023f48f0fef9665f1640ad7127e90ae4c4600a19cbde7fd374c4be1d43e
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl xz-utils devscripts equivs
RUN curl -fsSL "https://xpra.org/src/xpra-$XPRA_VERSION.tar.xz" -o /tmp/x.tar.xz \
 && echo "$XPRA_SHA256  /tmp/x.tar.xz" | sha256sum -c - && mkdir /src && tar xf /tmp/x.tar.xz -C /src --strip-components=1
WORKDIR /src
RUN ln -s packaging/debian/xpra debian && sed -i 's/^#resolute://' debian/control \
 && head -5 debian/changelog && mk-build-deps -i -r -t 'apt-get -y --no-install-recommends' debian/control
RUN apt-get install -y python3-pip && apt-get remove -y cython3; PIP_BREAK_SYSTEM_PACKAGES=1 pip3 install --no-cache-dir cython==3.3.2
RUN R=$(PYTHONPATH=. python3 -c 'from xpra.src_info import REVISION;print(REVISION)') && sed -i "1s/-/-r$R-/" debian/changelog && head -1 debian/changelog \
 && DEB_BUILD_OPTIONS=nocheck dpkg-buildpackage -b -us -uc -d
RUN mkdir /debs && mv /*.deb /debs/ && ls -la /debs

FROM $UBUNTU AS base
ARG UID=1000
ARG GID=1000
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 TZ=Asia/Tokyo
COPY --from=xpra-build /debs/xpra-common_*.deb /debs/xpra-codecs_*.deb /debs/xpra-x11_*.deb /debs/xpra-server_*.deb \
     /debs/xpra-client_*.deb /debs/xpra-client-gtk3_*.deb /debs/
RUN apt-get update && apt-get install -y --no-install-recommends tini tzdata xauth x11-xserver-utils \
      /debs/xpra-common_*.deb /debs/xpra-codecs_*.deb /debs/xpra-x11_*.deb
RUN userdel -r ubuntu 2>/dev/null; groupadd -g "$GID" display && useradd -m -u "$UID" -g "$GID" display

FROM base AS client
RUN apt-get install -y --no-install-recommends \
      /debs/xpra-client_*.deb /debs/xpra-client-gtk3_*.deb fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/*
USER display
WORKDIR /home/display
ENTRYPOINT ["tini", "-g", "--"]

FROM base AS server
RUN apt-get install -y --no-install-recommends \
      /debs/xpra-server_*.deb xvfb iproute2 procps \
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
