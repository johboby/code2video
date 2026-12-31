"""示例：一段用于生成讲解视频的小代码（会被真实执行并展示输出）。"""

def fib(n: int) -> list[int]:
    seq = [0, 1]
    while len(seq) < n:
        seq.append(seq[-1] + seq[-2])
    return seq[:n]


def main():
    values = fib(10)
    total = sum(values)
    print("fib(10) =", values)
    print("sum     =", total)
    for i, v in enumerate(values):
        print(f"  f({i:02d}) = {v:3d}")


if __name__ == "__main__":
    main()
