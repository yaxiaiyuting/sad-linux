#!/usr/bin/env python3
"""检查 index.html 的结构和本地资源引用。

用法： python3 tools/check-html.py index.html
退出码 0 = 通过，1 = 有问题
"""
import html.parser
import os
import re
import sys


class Checker(html.parser.HTMLParser):
    VOID = {"meta", "link", "img", "br", "hr", "input", "source",
            "area", "base", "col", "embed", "param", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.errors = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append((tag, self.getpos()))

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack:
            self.errors.append(f"多余的 </{tag}> @ 行 {self.getpos()[0]}")
            return
        open_tag, pos = self.stack.pop()
        if open_tag != tag:
            self.errors.append(
                f"标签不配对：<{open_tag}> @ 行 {pos[0]} vs </{tag}> @ 行 {self.getpos()[0]}")


def main(path):
    src = open(path, encoding="utf-8").read()
    base = os.path.dirname(os.path.abspath(path))

    checker = Checker()
    checker.feed(src)

    print(f"文件       {path}（{len(src.splitlines())} 行，{len(src)} 字符）")

    ok = True
    if checker.stack:
        ok = False
        print(f"未闭合     {len(checker.stack)} 个")
        for tag, pos in checker.stack[:5]:
            print(f"           <{tag}> 开于行 {pos[0]}")
    else:
        print("未闭合     0")

    if checker.errors:
        ok = False
        print(f"配对错误   {len(checker.errors)} 个")
        for e in checker.errors[:5]:
            print(f"           {e}")
    else:
        print("配对错误   0")

    # 本地资源是否都存在
    refs = set()
    for m in re.findall(r'(?:src|href)="([^"]+)"', src):
        if m.startswith(("http://", "https://", "data:", "#", "mailto:")):
            continue
        refs.add(m.split("#")[0].split("?")[0])
    missing = [r for r in sorted(refs) if r and not os.path.exists(os.path.join(base, r))]
    print(f"本地资源   {len(refs)} 个引用，{len(missing)} 个缺失")
    for r in missing:
        ok = False
        print(f"           缺 {r}")

    print("结论       " + ("✅ 通过" if ok else "⚠️ 有问题"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "index.html"))
