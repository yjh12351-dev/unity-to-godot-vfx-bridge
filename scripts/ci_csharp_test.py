"""Compile and run the dependency-free C# probe policy test."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "adapters" / "unity_urp" / "NativeProbePolicy.cs"
TEST = ROOT / "tests" / "ProbePolicyTests.cs"
PROJECT = """<Project Sdk=\"Microsoft.NET.Sdk\">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net8.0</TargetFramework>
    <ImplicitUsings>disable</ImplicitUsings>
    <Nullable>disable</Nullable>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include=\"NativeProbePolicy.cs\" />
    <Compile Include=\"ProbePolicyTests.cs\" />
  </ItemGroup>
</Project>
"""


def main() -> int:
    configured = os.environ.get("DOTNET_BIN", "dotnet")
    dotnet = shutil.which(configured) or configured
    if not POLICY.is_file() or not TEST.is_file():
        raise SystemExit("C# probe sources are missing")
    with tempfile.TemporaryDirectory(prefix="bridge-csharp-") as folder:
        work = Path(folder)
        (work / "NativeProbePolicy.cs").write_bytes(POLICY.read_bytes())
        (work / "ProbePolicyTests.cs").write_bytes(TEST.read_bytes())
        (work / "ProbePolicyTests.csproj").write_text(PROJECT, encoding="utf-8")
        subprocess.run(
            [dotnet, "restore", "--ignore-failed-sources", "--nologo"],
            cwd=work,
            check=True,
        )
        subprocess.run(
            [dotnet, "run", "--configuration", "Release", "--no-restore", "--nologo"],
            cwd=work,
            check=True,
        )
    print("C# probe policy compile and run completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
