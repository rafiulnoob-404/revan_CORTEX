// tiny syntax highlighter (shared by chat, tool output and file viewer)
function highlightCode(code, ext) {
  const hash = ['py', 'sh', 'yml', 'yaml', 'toml', 'ini', 'env', 'bat'].includes(ext);
  const slash = ['js', 'ts', 'jsx', 'tsx', 'css', 'java', 'c', 'cpp', 'go', 'rs', 'json', 'php'].includes(ext);
  const KW = {
    py: 'and as assert async await break class continue def del elif else except False finally for from global if import in is lambda None nonlocal not or pass raise return True try while with yield self',
    js: 'async await break case catch class const continue default delete do else export extends false finally for from function if import in instanceof let new null of return super switch this throw true try typeof undefined var void while yield',
    json: 'true false null'
  };
  const kws = new Set((KW[ext] || (slash ? KW.js : hash ? KW.py : '')).split(' '));
  const esc = escHtml;
  if (ext === 'html' || ext === 'htm' || ext === 'xml' || ext === 'svg') {
    return code.replace(/(<!--[\s\S]*?-->)|(<\/?[a-zA-Z][^>]*>)|([^<]+)/g, (m, c, tag, txt) => {
      if (c) return `<span class="tk-c">${esc(c)}</span>`;
      if (tag) return `<span class="tk-t">${esc(tag).replace(/(&quot;[^&]*?&quot;)/g, '</span><span class="tk-s">$1</span><span class="tk-t">')}</span>`;
      return esc(txt);
    });
  }
  const cm = hash ? '#[^\\n]*' : slash ? '\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/' : '(?!)';
  const re = new RegExp(`(${cm})|("(?:\\\\.|[^"\\\\\\n])*"|'(?:\\\\.|[^'\\\\\\n])*'|\`(?:\\\\.|[^\`\\\\])*\`)|(\\b\\d+(?:\\.\\d+)?\\b)|(\\b[A-Za-z_]\\w*\\b)`, 'g');
  let out = '', last = 0, m;
  while ((m = re.exec(code))) {
    out += esc(code.slice(last, m.index));
    if (m[1]) out += `<span class="tk-c">${esc(m[1])}</span>`;
    else if (m[2]) out += `<span class="tk-s">${esc(m[2])}</span>`;
    else if (m[3]) out += `<span class="tk-n">${m[3]}</span>`;
    else out += kws.has(m[4]) ? `<span class="tk-k">${m[4]}</span>` : m[4];
    last = re.lastIndex;
    if (m[0] === '') re.lastIndex++;
  }
  return out + esc(code.slice(last));
}


const LANG_EXT = { python: 'py', py: 'py', javascript: 'js', js: 'js', node: 'js', typescript: 'ts', ts: 'ts', jsx: 'js', tsx: 'ts', json: 'json', html: 'html', xml: 'xml', css: 'css', bash: 'sh', sh: 'sh', shell: 'sh', zsh: 'sh', powershell: 'ps1', bat: 'bat', cmd: 'bat', yaml: 'yml', yml: 'yml', toml: 'toml', ini: 'ini', java: 'java', c: 'c', cpp: 'cpp', go: 'go', rust: 'rs', php: 'php' };
const langToExt = l => LANG_EXT[(l || '').trim().toLowerCase()] || (l || '').trim().toLowerCase();
