"""Scope a prototype stylesheet under one root class so it cannot leak into the rest of the app.
usage: scope_css.py <in.css> <out.css> <root-class> [old=new ...]   (class renames applied first)"""
import re, sys
src, out, root = sys.argv[1], sys.argv[2], sys.argv[3]
css = open(src).read()
for pair in sys.argv[4:]:
    a, b = pair.split('=')
    css = re.sub(r'\.' + re.escape(a) + r'(?![\w-])', '.' + b, css)
css = css.replace("font-family: 'Geist'", "font-family: 'Geist Variable', 'Geist'")
R = '.' + root

def scope_sel(sel):
    s = sel.strip()
    if not s: return s
    if s in ('html', 'body', ':root', 'html, body'): return R
    s = re.sub(r'^(html|body)\b', R, s)
    if s.startswith(R): return s
    if re.match(r'^\.st-|^\.err\b', s):                      # state classes live on the root itself
        first, _, rest = s.partition(' ')
        return R + first + (' ' + rest if rest else '')
    return R + ' ' + s

def scope_block(text):
    res, i = [], 0
    while i < len(text):
        j = text.find('{', i)
        if j < 0: res.append(text[i:]); break
        head = text[i:j].strip()
        # matching close brace
        depth, k = 1, j + 1
        while depth and k < len(text):
            if text[k] == '{': depth += 1
            elif text[k] == '}': depth -= 1
            k += 1
        body = text[j + 1:k - 1]
        if head.startswith('@media') or head.startswith('@supports'):
            res.append(f'{head} {{{scope_block(body)}}}\n')
        elif head.startswith('@keyframes') or head.startswith('@property') or head.startswith('@font-face'):
            if head.startswith('@keyframes'):
                head = re.sub(r'@keyframes\s+([\w-]+)', lambda m: f'@keyframes si-{m.group(1)}', head)
            res.append(f'{head} {{{body}}}\n')
        else:
            sels = ', '.join(scope_sel(x) for x in head.split(','))
            res.append(f'{sels} {{{body}}}\n')
        i = k
    return ''.join(res)

# keyframe names get an si- prefix; update animation references
names = re.findall(r'@keyframes\s+([\w-]+)', css)
for n in names:
    css = re.sub(r'(animation(?:-name)?\s*:[^;{}]*?)\b' + re.escape(n) + r'\b', lambda m: m.group(1) + 'si-' + n, css)
css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
open(out, 'w').write('/* generated from the sign-in design prototype by scripts/scope_css.py; scoped under ' + R + ' */\n' + scope_block(css))
print('ok', len(names), 'keyframes')
