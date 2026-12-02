"""错误注入工具(辅助): 在容器上制造真实损伤并输出报告。

    python3 -m ric.tools.corrupt 输入.ric 输出.ric --op trash --block 5
操作: trash | drop | duplicate | dup-identical | truncate | index | restart | flip | zero
"""
import argparse
import json
import sys

from ..corrupt import Injector


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ric.tools.corrupt", description="RIC 错误注入器")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--op", required=True,
                    choices=["trash", "drop", "duplicate", "dup-identical",
                             "truncate", "index", "restart", "flip", "zero"])
    ap.add_argument("--block", type=int, default=0, help="目标块 id")
    ap.add_argument("--offset", type=int, default=0, help="flip/zero 的字节偏移")
    ap.add_argument("--length", type=int, default=16, help="flip/zero 的字节长度")
    args = ap.parse_args(argv)

    with open(args.input, "rb") as fh:
        inj = Injector(fh.read())
    if args.op == "trash":
        rep = inj.trash_block(args.block)
    elif args.op == "drop":
        rep = inj.drop_block(args.block)
    elif args.op == "duplicate":
        rep = inj.duplicate_block(args.block, mutate=True)
    elif args.op == "dup-identical":
        rep = inj.duplicate_block(args.block, mutate=False)
    elif args.op == "truncate":
        rep = inj.truncate_at_block(args.block)
    elif args.op == "index":
        rep = inj.corrupt_index()
    elif args.op == "restart":
        rep = inj.damage_restart(args.block)
    elif args.op == "flip":
        rep = inj.flip_bytes(args.offset, args.length)
    else:
        rep = inj.zero_bytes(args.offset, args.length)

    with open(args.output, "wb") as fh:
        fh.write(inj.bytes())
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
