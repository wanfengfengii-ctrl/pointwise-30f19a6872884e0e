import subprocess
import sys


def main():
    checks = [
        ['-m', 'unittest', 'discover', '-s', 'tests', '-v'],
        ['-m', 'fieldlog.demo', '--check'],
        ['-m', 'fieldlog.window'],
        ['-m', 'fieldlog.handover', '--check'],
    ]
    codes = []
    for args in checks:
        code = subprocess.run([sys.executable, *args]).returncode
        print(f'{" ".join(args)} exit={code}', flush=True)
        codes.append(code)
    return int(any(codes))


if __name__ == '__main__':
    raise SystemExit(main())
