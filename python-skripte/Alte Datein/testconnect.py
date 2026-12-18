import subprocess


def query_34980a(scpi: str) -> str:
    cmd = f"printf '{scpi}\\n' > /dev/usbtmc0; timeout 2 cat /dev/usbtmc0"

    print("CMD:", cmd)

    result = subprocess.run(
        ["bash", "-lc", cmd],
        text=True,
        capture_output=True,
    )

    print("return:", result.returncode)
    print("stdout:", repr(result.stdout))
    print("stderr:", repr(result.stderr))

    return result.stdout.strip()


answer = query_34980a("*IDN?")
print("ANSWER:", answer)
