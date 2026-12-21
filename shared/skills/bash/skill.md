---
name: bash
description: Bash command and flag cheat sheet for all file, text, web, archive, process, and document tasks. Read when syntax is uncertain or a command fails.
---

# Bash cheat sheet (non-interactive, Linux)

## Rules
- Always non-interactive: `-y`, `-f`, `--yes`. No editors (vim/nano), pagers (less), prompts.
- Quote paths with spaces: `"my file.txt"`. Single quotes = literal, double = expands `$VAR`.
- Chain: `a && b` (b if a ok), `a || b` (b if a fails), `a; b` (always).
- Limit output: `| head -n 50`, `| tail -n 50`, `wc -l`.
- Check result: `echo $?` (0 = ok), `test -f f && echo ok`.
- Timeout long jobs: `timeout 30 cmd`. Background: `nohup cmd > out.log 2>&1 &`.

## Files & dirs
- List: `ls -lah` | tree: `tree -L 2` | size: `du -sh *` | disk: `df -h`
- Make: `mkdir -p a/b/c` | `touch f`
- Copy: `cp -r src dst` | Move/rename: `mv src dst`
- Delete: `rm -f f` | `rm -rf dir` (no recovery; double-check path)
- Info: `file f` | `stat f` | `realpath f`
- Permissions: `chmod +x f` | `chmod -R 755 d` | `chown -R user:user d`
- Links: `ln -s target link`

## Read
- `cat f` | `head -n 20 f` | `tail -n 20 f` | `tail -f log`
- Range: `sed -n '10,30p' f` | with numbers: `cat -n f`
- Binary peek: `xxd f | head`

## Write (new files)
```
cat > f.txt << 'EOF'
content (quoted EOF = no $ expansion)
EOF
```
- Append: `echo "line" >> f` | `cat >> f << 'EOF' ... EOF`

## Edit (existing files)
- Replace text: `sed -i 's/old/new/g' f` (use `|` delimiter for paths: `s|/a|/b|g`)
- Replace on line N: `sed -i '5s/old/new/' f`
- Delete line(s): `sed -i '5d' f` | `sed -i '/pattern/d' f`
- Insert after match: `sed -i '/pattern/a new line' f` | before: `i`
- Multi-line / safe replace (python):
```
python3 - << 'PY'
p = "f"
s = open(p, encoding="utf-8").read()
s = s.replace("old", "new", 1)
open(p, "w", encoding="utf-8").write(s)
PY
```
- Apply diff: `patch -p1 < x.diff` | compare: `diff -u a b`

## Search
- Text in files: `grep -rn "text" .` | flags: `-i` ignore case, `-w` word, `-l` names only, `-v` invert, `-E` regex, `-C 2` context, `--include="*.py"`
- Faster: `rg -n "text"` (if installed)
- Find files: `find . -name "*.py"` | `-type f|d` | `-mtime -1` | `-size +10M` | `-maxdepth 2` | `-exec cmd {} \;`
- Locate command: `which cmd` | `command -v cmd`

## Text processing
- Columns: `awk '{print $1,$3}' f` | sep: `awk -F, '{print $2}' f`
- Cut: `cut -d, -f1,3 f`
- Sort/unique: `sort f | uniq -c | sort -rn`
- Count: `wc -l f` (lines), `wc -w` (words)
- Split: `tr ',' '\n'` | join lines: `paste -sd, f`
- JSON: `jq '.key' f` | `jq -r '.[].name' f` | pretty: `jq . f`
- Convert encoding: `iconv -f utf-8 -t utf-16 f`

## Web
- Fetch: `curl -sL URL -o out` | headers only: `curl -I URL` | fail on HTTP error: `-f`
- POST JSON: `curl -s -X POST URL -H 'Content-Type: application/json' -d '{"a":1}'`
- Auth header: `-H "Authorization: Bearer $TOKEN"`
- Download: `wget -q URL -O out` | resume: `-c`

## Archives
- zip: `zip -r out.zip dir` | `unzip -o x.zip -d dir` | list: `unzip -l x.zip`
- tar.gz: `tar -czf out.tgz dir` | `tar -xzf x.tgz -C dir` | list: `tar -tzf x.tgz`
- tar.xz: `tar -xJf x.txz` | gz only: `gunzip -k f.gz`
- rar: `unrar x -o+ f.rar dir/` | 7z: `7z x f.7z -odir`

## Processes & system
- `ps aux | grep name` | `pgrep -f name` | `kill PID` | `kill -9 PID` | `pkill -f name`
- Ports: `ss -tulpn` | `lsof -i :8000`
- Resources: `top -bn1 | head -15` | `free -h` | `uptime`
- Env: `export VAR=val` | `printenv VAR`
- Services: `systemctl status|start|stop|restart NAME` | logs: `journalctl -u NAME -n 50 --no-pager`
- Packages: `apt-get install -y pkg` | `pip install pkg --break-system-packages` | `npm i pkg`

## Python
- Run: `python3 f.py` | inline: `python3 -c "print(1)"`
- venv: `python3 -m venv .venv && . .venv/bin/activate`
- Deps: `pip install -r requirements.txt` | `pip freeze > requirements.txt`
- Always `encoding="utf-8"` when opening files (Bangla text).

## Git
- `git status -sb` | `git add -A && git commit -m "msg"` | `git log --oneline -10` | `git diff` | `git clone URL` | `git pull` | `git push`

## Documents & media
- PDF text: `pdftotext -layout f.pdf -` | pages to images: `pdftoppm -r 150 -png f.pdf out`
- Office to PDF: `soffice --headless --convert-to pdf f.docx`
- Office from code: python `python-docx`, `python-pptx`, `openpyxl`
- Images: `convert in.png -resize 50% out.png` | `identify f.png` | OCR: `tesseract img.png out -l eng` (Bangla: `-l ben`)
- Audio/video: `ffmpeg -i in.mp4 -vn out.mp3` | `ffmpeg -i in.mp4 -vf scale=-2:720 out.mp4`

## Browser automation
- Setup: `pip install playwright && playwright install --with-deps chromium`; run headless only.
- Quick screenshot: `playwright screenshot --full-page URL out.png`

## Misc
- Date: `date +%F_%T` | sleep: `sleep 2`
- Hash: `sha256sum f` | base64: `base64 f` / `base64 -d`
- Random: `openssl rand -hex 16`
