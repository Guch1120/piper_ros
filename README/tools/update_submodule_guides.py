#!/usr/bin/env python3
"""サブモジュールの案内 README (README/submodule__*.md) の自動生成部分を、今の checkout に合わせて書き直す。

サブモジュールのブランチやコミットを切り替えたら、リポジトリのルートで実行する:

    python3 README/tools/update_submodule_guides.py

書き直すのは各ファイルの
    <!-- BEGIN AUTO: update_submodule_guides.py -->
    ...
    <!-- END AUTO: update_submodule_guides.py -->
の間だけ (取得元・ブランチ・コミット、最初に読む README、中にある Markdown の一覧)。
「概要」「このプロジェクトでの使われ方」など、それより上の手書き部分は変えない。

一覧の各ファイルに付けた説明 (`- [`path`](...) — 説明`) は、そのファイルが残っている限り引き継ぐ。
新しく増えたファイルは説明なしで「そのほか」に入り、消えたファイルは一覧から外れる。
説明を足したいときは、自動生成部分の行末に ` — 説明` を書けば次回以降も残る。

.gitmodules にあって案内 README がまだないサブモジュールは、手書き部分を空欄にした雛形を作る。
取得していない (中身が空の) サブモジュールは書き換えずに飛ばす。
"""
import os
import re
import subprocess
import sys

ROOT = subprocess.run(['git', 'rev-parse', '--show-toplevel'], capture_output=True,
                      text=True, check=True).stdout.strip()
README_DIR = os.path.join(ROOT, 'README')
BEGIN = '<!-- BEGIN AUTO: update_submodule_guides.py -->'
END = '<!-- END AUTO: update_submodule_guides.py -->'
# 一覧の行: - [`path`](<link>) — 説明   /  表の行: | [`path`](<link>) | 説明 |
ITEM_RE = re.compile(r'\[`([^`]+)`\]\(<?[^)>]*>?\)\s*(?:—\s*(.*?)|\|\s*(.*?)\s*\|)?\s*$')
TOP_READMES = ('README.md', 'README.MD', 'readme.md', 'README.rst', 'README')


def git(*args, cwd=ROOT):
    r = subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ''


def submodules():
    out = git('config', '-f', '.gitmodules', '--get-regexp', r'^submodule\..*\.path$')
    for line in out.splitlines():
        key, path = line.split(None, 1)
        name = key[len('submodule.'):-len('.path')]
        yield name, path.strip()


def guide_path(path):
    return os.path.join(README_DIR, 'submodule__' + path.strip('/').replace('/', '__') + '.md')


def link(path, rel):
    return '<../%s/%s>' % (path, rel)


def old_descriptions(text):
    """既存ファイル (自動生成部分、または旧形式の表と一覧) から {path: 説明} を順序つきで拾う。"""
    if BEGIN in text and END in text:
        text = text[text.index(BEGIN):text.index(END)]
    descs = {}
    for line in text.splitlines():
        m = ITEM_RE.search(line)
        if m:
            d = (m.group(2) or m.group(3) or '').strip()
            descs.setdefault(m.group(1), d)
    return descs


def auto_block(name, path, descs):
    sub = os.path.join(ROOT, path)
    url = git('config', '-f', '.gitmodules', 'submodule.%s.url' % name)
    branch_cfg = git('config', '-f', '.gitmodules', 'submodule.%s.branch' % name) or '(指定なし)'
    pinned = git('ls-tree', 'HEAD', path).split()
    pinned = pinned[2][:7] if len(pinned) >= 3 else '(なし)'
    head = git('rev-parse', '--short=7', 'HEAD', cwd=sub)
    branch = git('rev-parse', '--abbrev-ref', 'HEAD', cwd=sub)
    branch = 'detached HEAD' if branch in ('', 'HEAD') else branch
    files = sorted(f for f in git('ls-files', cwd=sub).splitlines()
                   if f.lower().endswith('.md'))

    L = [BEGIN,
         '<!-- この印の間は README/tools/update_submodule_guides.py が書き直します。'
         '説明は行末の「 — 説明」だけ手で足せます -->', '']
    top = next((f for f in TOP_READMES if os.path.isfile(os.path.join(sub, f))), None)
    L += ['## まず読むもの', '']
    if top:
        L.append('このサブモジュールの使い方は、サブモジュール自身の文書が正です。まず '
                 '[`%s`](%s) を読んでください。この案内には、概要とこのプロジェクトでの使われ方だけを'
                 '書いています。' % (top, link(path, top)))
    else:
        L.append('このサブモジュールの使い方は、サブモジュール自身の文書が正です。'
                 '下の一覧から読んでください。')
    L += ['', '## サブモジュールのブランチを切り替えたら', '',
          'この案内の下半分(取得元と Markdown の一覧)は、その時点の checkout から自動生成しています。'
          'サブモジュールのブランチやコミットを切り替えたら、リポジトリのルートで次を実行して'
          '作り直してください。', '',
          '```bash', 'python3 README/tools/update_submodule_guides.py', '```', '',
          '「概要」「このプロジェクトでの使われ方」は手書きなので、役割が変わったときは手で直してください。',
          '', '## 取得元(%s 時点)' % head, '',
          '| 項目 | 値 |', '|---|---|',
          '| リポジトリ | `%s` |' % url,
          '| ブランチ(`.gitmodules`) | %s |' % branch_cfg,
          '| 親リポジトリが固定しているコミット | `%s` |' % pinned,
          '| この clone で checkout しているもの | `%s`(%s) |' % (head, branch), '']
    if head[:7] != pinned[:7]:
        L += ['この clone では、親リポジトリが固定しているコミットとは別のものを checkout しています。'
              '`git submodule update` を実行すると固定コミットに戻るので注意してください。', '']
    L += ['取得していない(フォルダが空の)ときは、リポジトリのルートで次を実行します。', '',
          '```bash', 'git submodule update --init %s' % path, '```', '',
          '## 中にある Markdown(%d 件、`%s` 時点)' % (len(files), head), '',
          'リンクは `README/` からの相対パスです。サブモジュールを取得した clone の中でだけ開けます'
          '(GitHub の画面ではサブモジュールの中へは辿れません)。', '']
    main = [f for f in descs if descs[f] and f in files]
    rest = [f for f in files if f not in main]
    if main:
        L += ['### 主な文書', '']
        L += ['- [`%s`](%s) — %s' % (f, link(path, f), descs[f]) for f in main]
        L.append('')
    if rest:
        L += ['### そのほか' if main else '### 一覧', '']
        L += ['- [`%s`](%s)' % (f, link(path, f)) for f in rest]
        L.append('')
    L.append(END)
    return '\n'.join(L), len(files), head, branch


def skeleton(path):
    return ('> このファイルは サブモジュール `%s/` の案内 README です。サブモジュールの中のファイルは'
            '外部リポジトリのものなので動かさず、ここから参照します。\n\n# %s\n\n'
            '## 概要\n\n(TODO: 何のリポジトリか)\n\n## このプロジェクトでの使われ方\n\n(TODO)\n\n'
            % (path, os.path.basename(path)))


def main():
    changed = 0
    for name, path in submodules():
        sub = os.path.join(ROOT, path)
        if not os.path.isdir(sub) or not os.listdir(sub):
            print('[skip] %s: 取得されていません (git submodule update --init %s)' % (path, path))
            continue
        gp = guide_path(path)
        text = open(gp, encoding='utf-8').read() if os.path.exists(gp) else skeleton(path)
        descs = old_descriptions(text)
        block, n, head, branch = auto_block(name, path, descs)
        if BEGIN in text and END in text:
            new = text[:text.index(BEGIN)] + block + text[text.index(END) + len(END):]
        elif '\n## 取得元' in text:     # 旧形式: 「## 取得元」以降を置き換える
            new = text[:text.index('\n## 取得元') + 1] + block + '\n'
        else:
            new = text.rstrip('\n') + '\n\n' + block + '\n'
        if not new.endswith('\n'):
            new += '\n'
        if new != text:
            with open(gp, 'w', encoding='utf-8') as f:
                f.write(new)
            changed += 1
        print('[ok]   %s: %s (%s), Markdown %d 件 -> %s'
              % (path, head, branch, n, os.path.relpath(gp, ROOT)))
    print('%d 件を更新しました' % changed)
    return 0


if __name__ == '__main__':
    sys.exit(main())
