import os

HERE = os.path.dirname(os.path.abspath(__file__))
p = os.path.normpath(os.path.join(HERE, "..", "server", "savedata_server.py"))
src = open(p, encoding="utf-8").read()
start = src.index('PAGE = r"""')
end = src.index('"""', start + len('PAGE = r"""')) + 3
new_block = ('PAGE = open(os.path.join(HERE, "dashboard_page.html"), '
             'encoding="utf-8").read()')
src = src[:start] + new_block + src[end:]
open(p, "w", encoding="utf-8", newline="\n").write(src)
print("spliced", start, end)
