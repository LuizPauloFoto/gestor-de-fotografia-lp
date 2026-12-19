#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Prepara uma versão do Gestão de Casamentos LP.

  python ferramentas/publicar.py --notas "O que mudou"
      lê a versão de programa/app.py (VERSAO) e gera atualizacao/versao.json + atualizacao/Gestao-Casamentos-atualizacao.zip
      (é isso que o programa baixa do GitHub quando você clica em "Atualizar agora").

  python ferramentas/publicar.py --setup python-3.12.8-embed-amd64.zip --makensis /caminho/makensis
      além disso monta o Python embutido e gera dist/Gestao-Casamentos-LP-Setup-<versao>.exe
      (o Setup passa de 100 MB? então não vai no repositório: anexe a um Release no GitHub).
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PROG = RAIZ / "programa"
ZIP_NOME = "Gestao-Casamentos-atualizacao.zip"


def versao():
    m = re.search(r'^VERSAO\s*=\s*"([^"]+)"', (PROG / "app.py").read_text(encoding="utf-8"), re.M)
    if not m:
        sys.exit("Não achei VERSAO em programa/app.py")
    return m.group(1)


def copiar_programa(destino):
    destino.mkdir(parents=True, exist_ok=True)
    for f in sorted(PROG.rglob("*")):
        rel = f.relative_to(PROG)
        if "__pycache__" in rel.parts or rel.parts[0] in ("dados", "_antes_da_atualizacao") or rel.name == "config.json":
            continue
        if f.is_file():
            (destino / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, destino / rel)


def gerar_atualizacao(notas):
    v = versao()
    (RAIZ / "atualizacao").mkdir(exist_ok=True)
    alvo = RAIZ / "atualizacao" / ZIP_NOME
    tmp = Path(tempfile.mkdtemp())
    try:
        copiar_programa(tmp / "programa")
        if alvo.exists():
            alvo.unlink()
        with zipfile.ZipFile(alvo, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for f in sorted((tmp / "programa").rglob("*")):
                if f.is_file():
                    z.write(f, "programa/" + f.relative_to(tmp / "programa").as_posix())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    (RAIZ / "atualizacao" / "versao.json").write_text(
        json.dumps({"version": v, "file": ZIP_NOME, "notes": notas}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Atualização {v} gerada: {alvo.name} ({alvo.stat().st_size // 1024} KB)")
    return v


def montar_python(zip_py, dist):
    py = dist / "python"
    shutil.rmtree(py, ignore_errors=True)
    py.mkdir(parents=True)
    with zipfile.ZipFile(zip_py) as z:
        z.extractall(py)
    pth = next(py.glob("python*._pth"), None)
    if not pth:
        sys.exit("Esse zip não parece ser o Python embutido (faltou o arquivo python3xx._pth).")
    # liga o site-packages (sem isso o pip e os pacotes instalados não são encontrados)
    pth.write_text("\n".join(l for l in pth.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#") and l.strip() != "import site")
                   + "\nLib\\site-packages\n.\nimport site\n", encoding="utf-8")
    sp = py / "Lib" / "site-packages"
    sp.mkdir(parents=True)
    wh = dist / "_pip"
    shutil.rmtree(wh, ignore_errors=True)
    subprocess.run([sys.executable, "-m", "pip", "download", "pip", "--no-deps", "--only-binary=:all:", "-d", str(wh)], check=True)
    for w in wh.glob("pip-*.whl"):
        with zipfile.ZipFile(w) as z:
            z.extractall(sp)
    shutil.rmtree(wh, ignore_errors=True)
    print("Python embutido pronto (com pip):", pth.name)


def gerar_setup(zip_py, makensis):
    v = versao()
    dist = RAIZ / "dist"
    shutil.rmtree(dist / "programa", ignore_errors=True)
    copiar_programa(dist / "programa")
    montar_python(Path(zip_py), dist)
    subprocess.run([makensis, f"-DVER={v}", str(RAIZ / "instalador" / "setup.nsi")], check=True)
    exe = dist / f"Gestao-Casamentos-LP-Setup-{v}.exe"
    print("Setup gerado:", exe, f"({exe.stat().st_size // 1024 // 1024} MB)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--notas", default="")
    ap.add_argument("--setup", help="zip do Python embutido (python-3.x.x-embed-amd64.zip)")
    ap.add_argument("--makensis", default="makensis")
    a = ap.parse_args()
    if a.notas or not a.setup:
        gerar_atualizacao(a.notas)
    if a.setup:
        gerar_setup(a.setup, a.makensis)
