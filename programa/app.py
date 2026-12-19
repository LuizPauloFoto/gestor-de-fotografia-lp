#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gestão de Casamentos · Luiz Paulo Fotografia (versão desktop em Python)

Como funciona
  - Este programa abre um servidor LOCAL (só este computador enxerga) e abre o sistema numa janela.
  - Os dados ficam em arquivos na própria pasta do programa (um arquivo por casamento).
  - Para usar em outro computador, deixe a pasta inteira no Google Drive (Drive para computador).

Uso
  python app.py                    abre o sistema
  python app.py --pasta D:\\Drive\\Casamentos\\dados   usa outra pasta de dados
  python app.py --porta 8800       usa outra porta
  python app.py --sem-janela       só liga o servidor (abra http://127.0.0.1:8765 no navegador)

Só usa a biblioteca padrão do Python 3.8+ (não precisa instalar nada).
"""
import argparse
import collections
import traceback
import base64
import datetime
import hashlib
import io
import math
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import struct
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
import zipfile
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, unquote, parse_qs

BASE = Path(__file__).resolve().parent
VERSAO = "1.0.0"
GITHUB_REPO = "LuizPauloFoto/gestor-de-fotografia-lp"
GITHUB_RAW = os.environ.get("GESTAO_GITHUB_RAW") or f"https://raw.githubusercontent.com/{GITHUB_REPO}/HEAD/atualizacao/"
# Instalado pelo Setup.exe: o Python fica em ..\python e os dados do usuário em %APPDATA%
INSTALADO = (BASE.parent / "python" / "python.exe").exists()
COLECOES = ("casamentos", "pacotes", "galerias", "config", "locais", "recibos", "clientes", "despesas")
ID_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,119}$")
EXT_POR_TIPO = {
    "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
    "image/heic": "heic", "application/pdf": "pdf",
}
MAX_JSON = 6 * 1024 * 1024
MAX_ARQUIVO = 25 * 1024 * 1024
MAX_PASTA = 400 * 1024 * 1024
EXT_PASTA = {'.docx', '.html', '.txt', '.pdf', '.zip', '.ics', '.json', '.jpg', '.jpeg', '.png', '.webp', '.gif', '.mp4'}
TRAVA = threading.Lock()

# Os dados ficam na MESMA pasta de onde o programa é executado (casamentos, pacotes, galerias... ao lado do app.py).
# Ao atualizar o programa, copie só app.py/index.html/jszip.min.js por cima: as pastas de dados não são tocadas.
RAIZ_USUARIO = BASE
if INSTALADO:
    # versão instalada: os dados ficam fora da pasta do programa, então atualizar ou reinstalar nunca mexe neles
    RAIZ_USUARIO = Path(os.environ.get("APPDATA") or Path.home()) / "Gestao de Casamentos"
DADOS_PADRAO = RAIZ_USUARIO
DADOS = DADOS_PADRAO
CONFIG_ARQ = RAIZ_USUARIO / "config.json"
CONFIG_ANTIGO = BASE / "config.json"
RAIZ_ANTIGA = Path.home() / "GestaoCasamentos"   # onde as versões anteriores guardavam os dados
AVISO = ""


# ---------------------------------------------------------------- arquivos
def pasta(col):
    p = DADOS / col
    p.mkdir(parents=True, exist_ok=True)
    return p


def gravar_atomico(destino: Path, conteudo: bytes):
    """Grava num arquivo temporário e troca de nome: nunca deixa um arquivo pela metade."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(destino.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(conteudo)
        os.replace(tmp, destino)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def listar(col):
    docs = []
    for f in sorted(pasta(col).glob("*.json")):
        try:
            dados = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(dados, dict):
                docs.append({"id": f.stem, "data": dados})
        except (OSError, ValueError):
            continue  # arquivo ainda sincronizando ou corrompido: ignora
    return docs


def carimbo(col):
    """Muda sempre que algum arquivo da coleção muda (usado para atualizar a tela)."""
    partes = []
    for f in sorted(pasta(col).glob("*.json")):
        try:
            st = f.stat()
            partes.append(f"{f.name}:{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            pass
    return str(hash(tuple(partes))) + ":" + str(len(partes))


def achar_arquivo(id_):
    if not ID_OK.match(id_):
        return None
    for f in pasta("arquivos").glob(id_ + ".*"):
        return f
    return None


BACKUP_STATUS = {"quando": "", "ok": None, "msg": "", "extra_quando": "", "extra_ok": None, "extra_msg": ""}


def _dados_mais_recente():
    m = 0.0
    for sub in COLECOES + ("arquivos",):
        for f in pasta(sub).glob("*"):
            try:
                m = max(m, f.stat().st_mtime)
            except OSError:
                pass
    return m


def _escrever_zip(destino: Path):
    tmp = destino.with_name(destino.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for sub in COLECOES + ("arquivos",):
            for f in pasta(sub).glob("*"):
                if f.is_file() and not f.name.endswith(".tmp"):
                    z.write(f, f"{sub}/{f.name}")
    tmp.replace(destino)


def _agora_txt():
    return time.strftime("%d/%m/%Y %H:%M")


def copiar_backup_extra(arq: Path):
    """Copia o backup do dia também para a pasta escolhida (ex.: uma pasta do Google Drive)."""
    extra = (ler_config().get("backup_extra") or "").strip()
    if not extra:
        return
    try:
        pe = Path(extra).expanduser()
        pe.mkdir(parents=True, exist_ok=True)
        dest = pe / arq.name
        if not dest.exists() or dest.stat().st_mtime < arq.stat().st_mtime - 1:
            tmp = pe / (arq.name + ".tmp")
            shutil.copy2(arq, tmp)
            tmp.replace(dest)
        for velho in sorted(pe.glob("dados-*.zip"))[:-30]:
            try:
                velho.unlink()
            except OSError:
                pass
        BACKUP_STATUS.update(extra_quando=_agora_txt(), extra_ok=True, extra_msg=f"Cópia em {pe}")
    except OSError as e:
        BACKUP_STATUS.update(extra_quando=_agora_txt(), extra_ok=False, extra_msg=f"Não consegui copiar para {extra}: {e}")


def backup_diario(forcar=False):
    """Uma cópia zip dos dados por dia (últimas 30), renovada se os dados mudaram; e cópia na pasta extra."""
    destino = DADOS / "backup"
    destino.mkdir(parents=True, exist_ok=True)
    hoje = destino / f"dados-{date.today().isoformat()}.zip"
    precisa = forcar or not hoje.exists()
    if not precisa:
        try:
            st = hoje.stat().st_mtime
            precisa = (time.time() - st > 3 * 3600) and _dados_mais_recente() > st
        except OSError:
            precisa = False
    if precisa:
        try:
            _escrever_zip(hoje)
            BACKUP_STATUS.update(quando=_agora_txt(), ok=True, msg=f"Backup do dia salvo em {destino}")
        except OSError as e:
            BACKUP_STATUS.update(quando=_agora_txt(), ok=False, msg=f"Falhou: {e}")
            raise
    for velho in sorted(destino.glob("dados-*.zip"))[:-30]:
        try:
            velho.unlink()
        except OSError:
            pass
    if hoje.exists():
        copiar_backup_extra(hoje)
    return hoje


def backup_info():
    destino = DADOS / "backup"
    arqs = []
    for f in sorted(destino.glob("dados-*.zip"), reverse=True)[:6]:
        try:
            arqs.append({"nome": f.name, "kb": round(f.stat().st_size / 1024), "quando": time.strftime("%d/%m/%Y %H:%M", time.localtime(f.stat().st_mtime))})
        except OSError:
            pass
    return {"extra": ler_config().get("backup_extra") or "", "pasta_local": str(destino), "status": dict(BACKUP_STATUS), "arquivos": arqs}


def exportar_tudo():
    """Zip com todos os dados agora (para baixar)."""
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for sub in COLECOES + ("arquivos",):
            for f in pasta(sub).glob("*"):
                if f.is_file() and not f.name.endswith(".tmp"):
                    z.write(f, f"{sub}/{f.name}")
    return buf.getvalue()


def iniciar_backups():
    def laco():
        while True:
            time.sleep(1800)
            try:
                backup_diario()
            except Exception:  # noqa
                pass
    threading.Thread(target=laco, daemon=True).start()


def nome_seguro(n):
    n = os.path.basename(str(n or '').replace('\\', '/'))
    n = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', n).strip(' .')
    return n[:150]


def pasta_do_cliente(p):
    p = str(p or '').strip().strip('"')
    if not p:
        raise ValueError('Informe a pasta do cliente.')
    caminho = Path(os.path.expanduser(p))
    if not caminho.is_absolute():
        raise ValueError('Informe o caminho completo da pasta (ex.: C:\\Clientes\\Maria e José).')
    return caminho


# ---------- curadoria de fotos ----------
EXT_FOTO = {'.jpg', '.jpeg', '.png'}
EXT_RAW = {'.cr2', '.cr3', '.crw', '.nef', '.nrw', '.arw', '.srf', '.sr2', '.raf', '.orf', '.rw2', '.dng', '.pef', '.srw', '.3fr', '.erf', '.kdc', '.mrw', '.raw', '.x3f', '.iiq'}
PASTA_SELECIONADAS = 'SELECIONADAS PARA EDIÇÃO'
PASTAS_IGNORAR = {PASTA_SELECIONADAS.lower(), 'editadas', 'curadoria', 'stories', 'projeto stories', 'projeto video', 'videos', 'comprovantes'}
ROTULOS_LR = {'verde': 'Green', 'vermelho': 'Red', 'amarelo': 'Yellow', 'roxo': 'Purple'}
_RE_MARC = re.compile(b'\xff[^\x00\xd0-\xd7\xff]')


def sub_seguro(sub):
    partes = [nome_seguro(x) for x in re.split(r'[\\/]+', str(sub or '')) if x.strip()]
    if any(x in ('', '.', '..') for x in partes):
        raise ValueError('Subpasta inválida.')
    return Path(*partes) if partes else Path()


def pasta_fotos(base, sub):
    alvo = base / sub_seguro(sub)
    if not alvo.is_dir():
        raise ValueError('A pasta não existe: ' + str(alvo))
    return alvo


def _jpeg_fim(d, ini):
    """Anda pelos blocos do JPEG que começa em ini e devolve o fim (None se não for um JPEG inteiro)."""
    i = ini + 2
    n = len(d)
    while i + 4 <= n:
        if d[i] != 0xFF:
            return None
        m = d[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m == 0xD9:
            return i + 2
        if m == 0xDA:
            ln = int.from_bytes(d[i + 2:i + 4], 'big')
            j = _RE_MARC.search(d, i + 2 + ln)
            if not j:
                return None
            i = j.start()
            continue
        if 0xD0 <= m <= 0xD7 or m == 0x01:
            i += 2
            continue
        i += 2 + int.from_bytes(d[i + 2:i + 4], 'big')
    return None


def previa_jpeg(f):
    if f.suffix.lower() in EXT_FOTO:
        return f.read_bytes()
    import mmap
    with open(f, 'rb') as a:
        try:
            mm = mmap.mmap(a.fileno(), 0, access=mmap.ACCESS_READ)
        except (ValueError, OSError):
            return None
        with mm:
            melhor = None
            pos = 0
            while True:
                i = mm.find(b'\xff\xd8\xff', pos)
                if i < 0:
                    break
                fim = _jpeg_fim(mm, i)
                if fim:
                    if melhor is None or fim - i > melhor[1] - melhor[0]:
                        melhor = (i, fim)
                    pos = fim
                else:
                    pos = i + 3
            return mm[melhor[0]:melhor[1]] if melhor else None


def _tiff_campos(d):
    """d começa no cabeçalho TIFF. Devolve (orientação 1-8, data 'AAAA-MM-DDTHH:MM:SS' ou '')."""
    if len(d) < 8 or d[:2] not in (b'II', b'MM'):
        return 1, ''
    en = 'little' if d[:2] == b'II' else 'big'

    def u16(o):
        return int.from_bytes(d[o:o + 2], en)

    def u32(o):
        return int.from_bytes(d[o:o + 4], en)

    def ifd(off):
        out = {}
        if off <= 0 or off + 2 > len(d):
            return out
        for k in range(min(u16(off), 300)):
            e = off + 2 + k * 12
            if e + 12 > len(d):
                break
            tag, typ, cnt = u16(e), u16(e + 2), u32(e + 4)
            if tag == 0x0112:
                out[tag] = u16(e + 8)
            elif tag == 0x8769:
                out[tag] = u32(e + 8)
            elif tag in (0x9003, 0x0132) and typ == 2 and cnt >= 19:
                vo = u32(e + 8)
                if vo + 19 <= len(d):
                    out[tag] = d[vo:vo + 19].decode('ascii', 'ignore')
        return out
    try:
        i0 = ifd(u32(4))
        ori = i0.get(0x0112, 1)
        data = i0.get(0x9003, i0.get(0x0132, ''))
        if 0x8769 in i0:
            data = ifd(i0[0x8769]).get(0x9003, data)
    except Exception:
        return 1, ''
    if data and re.match(r'^\d{4}:\d\d:\d\d \d\d:\d\d:\d\d$', data):
        data = data[:4] + '-' + data[5:7] + '-' + data[8:10] + 'T' + data[11:]
    else:
        data = ''
    return (ori if 1 <= ori <= 8 else 1), data


def _exif_jpeg(d, ini=0):
    i = ini + 2
    while i + 4 <= len(d) and d[i] == 0xFF:
        m = d[i + 1]
        ln = int.from_bytes(d[i + 2:i + 4], 'big')
        if m == 0xE1 and d[i + 4:i + 10] == b'Exif\x00\x00':
            return _tiff_campos(d[i + 10:i + 2 + ln])
        if m == 0xDA or ln < 2:
            break
        i += 2 + ln
    return 1, ''


def exif_basico(f):
    """Orientação e data/hora de captura, lendo só o começo do arquivo (JPG, RAW em TIFF, CR3, RAF)."""
    try:
        suf = f.suffix.lower()
        with open(f, 'rb') as a:
            h = a.read(70000 if suf in EXT_FOTO else 400000)
        if suf in ('.jpg', '.jpeg'):
            return _exif_jpeg(h) if h[:2] == b'\xff\xd8' else (1, '')
        if suf == '.png':
            return 1, ''
        if h[4:8] == b'ftyp' or b'CMT1' in h:       # CR3
            o, d = 1, ''
            i = h.find(b'CMT1')
            if i >= 0:
                o, d = _tiff_campos(h[i + 4:])
            j = h.find(b'CMT2')
            if j >= 0:
                d = _tiff_campos(h[j + 4:])[1] or d
            return o, d
        if h[:8] == b'FUJIFILM':
            i = h.find(b'\xff\xd8\xff')
            return _exif_jpeg(h, i) if i >= 0 else (1, '')
        return _tiff_campos(h)
    except Exception:
        return 1, ''


def listar_fotos(base, sub):
    alvo = pasta_fotos(base, sub)
    fotos, subs = [], []
    for f in sorted(alvo.iterdir(), key=lambda x: x.name.lower()):
        if f.is_file() and f.suffix.lower() in (EXT_FOTO | EXT_RAW):
            fotos.append({'nome': f.name, 'raw': f.suffix.lower() in EXT_RAW, 'mtime': int(f.stat().st_mtime), 'caminho': f})
        elif f.is_dir() and f.name.lower() not in PASTAS_IGNORAR and not f.name.startswith('.'):
            try:
                q = sum(1 for x in f.iterdir() if x.is_file() and x.suffix.lower() in (EXT_FOTO | EXT_RAW))
            except OSError:
                q = 0
            subs.append({'nome': f.name, 'qtd': q})
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        datas = list(ex.map(lambda x: exif_basico(x['caminho'])[1], fotos))
    for x, d in zip(fotos, datas):
        x['data'] = d
        del x['caminho']
    return {'fotos': fotos, 'subpastas': subs}


def _xmp(cor):
    rot = ROTULOS_LR.get(cor, '')
    return ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
            '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Luiz Paulo Fotografia">\n'
            ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
            '  <rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Label="%s"/>\n'
            ' </rdf:RDF>\n</x:xmpmeta>\n<?xpacket end="w"?>\n') % rot


def _livre(destino):
    if not destino.exists():
        return destino
    i = 2
    while True:
        t = destino.with_name('%s (%d)%s' % (destino.stem, i, destino.suffix))
        if not t.exists():
            return t
        i += 1


def mover_selecionadas(dados):
    base = pasta_do_cliente(dados.get('pasta'))
    alvo = pasta_fotos(pasta_do_cliente(dados.get('origem') or dados.get('pasta')), dados.get('sub'))
    dest = alvo / PASTA_SELECIONADAS      # sempre dentro da pasta onde as fotos estão
    dest.mkdir(parents=True, exist_ok=True)
    movidas, erros, linhas = 0, [], []
    for it in dados.get('itens') or []:
        nome = nome_seguro(it.get('nome'))
        cor = it.get('cor') if it.get('cor') in ROTULOS_LR else 'verde'
        f = alvo / nome
        if not nome or not f.is_file():
            erros.append(nome + ' (não encontrado)')
            continue
        irmaos = [x for x in alvo.iterdir() if x.is_file() and x.stem.lower() == f.stem.lower() and x.suffix.lower() in (EXT_FOTO | EXT_RAW | {'.xmp'})]
        try:
            for x in irmaos:
                if x.suffix.lower() != '.xmp':
                    shutil.move(str(x), str(_livre(dest / x.name)))
                else:
                    x.unlink()
            (dest / (f.stem + '.xmp')).write_text(_xmp(cor), encoding='utf-8')
            movidas += 1
            linhas.append((f.name, cor, ROTULOS_LR[cor]))
        except OSError as e:
            erros.append(nome + ' (' + str(e) + ')')
    if linhas:
        csv_p = dest / 'curadoria.csv'
        antigas = []
        if csv_p.is_file():
            antigas = [l for l in csv_p.read_text(encoding='utf-8-sig').splitlines()[1:] if l.strip()]
        novas = ['%s;%s;%s' % l for l in linhas]
        nomes_novos = {l[0] for l in linhas}
        antigas = [l for l in antigas if l.split(';')[0] not in nomes_novos]
        csv_p.write_text('\ufeffarquivo;cor;rotulo_lightroom\n' + '\n'.join(antigas + novas) + '\n', encoding='utf-8')
        (dest / 'LEIA-ME_LIGHTROOM.txt').write_text(
            'Fotos selecionadas para edição (curadoria do sistema Luiz Paulo Fotografia)\n\n'
            'Cada foto tem um arquivo .xmp com o mesmo nome. O Lightroom lê esse arquivo ao importar e já mostra\n'
            'o rótulo de cor (verde = foto selecionada).\n'
            'Como usar: no Lightroom Classic, importe esta pasta (Arquivo > Importar fotos). Se as fotos já estiverem\n'
            'no catálogo, selecione-as e use Metadados > Ler metadados do arquivo.\n'
            'A lista completa está em curadoria.csv.\n', encoding='utf-8')
    return {'movidas': movidas, 'erros': erros, 'destino': str(dest), 'movidos': [l[0] for l in linhas]}


# ---------- OpenCV (opcional: se não houver, instala sozinho em segundo plano) ----------
CV = {'ok': False, 'instalando': False, 'erro': '', 'versao': '', 'opencl': False, 'usa_opencl': False}
cv2 = None
np = None


def _jpeg_dim(d):
    i = 2
    n = len(d)
    while i + 9 < n:
        if d[i] != 0xFF:
            i += 1
            continue
        m = d[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            return int.from_bytes(d[i + 7:i + 9], 'big'), int.from_bytes(d[i + 5:i + 7], 'big')
        if m == 0xD8 or 0xD0 <= m <= 0xD7 or m == 0x01:
            i += 2
            continue
        i += 2 + int.from_bytes(d[i + 2:i + 4], 'big')
    return None



def _rodar(cmd, timeout=10):
    try:
        kw = {}
        if os.name == 'nt':
            kw['creationflags'] = 0x08000000      # sem abrir janela preta
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
        return r.stdout or ''
    except Exception:
        return ''


def info_gpu():
    """Lê as placas de vídeo do computador (Windows, macOS e Linux) e o dispositivo OpenCL."""
    placas = []
    if os.name == 'nt':
        saida = _rodar(['powershell', '-NoProfile', '-NonInteractive', '-Command',
                        'Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion | ConvertTo-Json -Compress'], 15)
        try:
            d = json.loads(saida) if saida.strip() else []
            if isinstance(d, dict):
                d = [d]
            for x in d:
                placas.append({'nome': x.get('Name') or '', 'vram': int(x.get('AdapterRAM') or 0), 'driver': x.get('DriverVersion') or ''})
        except Exception:
            pass
        if not placas:
            for lin in _rodar(['wmic', 'path', 'win32_videocontroller', 'get', 'name,adapterram,driverversion', '/format:csv'], 15).splitlines():
                c = [t.strip() for t in lin.split(',')]
                if len(c) >= 5 and c[0] and c[0] != 'Node':
                    try:
                        placas.append({'nome': c[3], 'vram': int(c[1] or 0), 'driver': c[2]})
                    except ValueError:
                        placas.append({'nome': c[3], 'vram': 0, 'driver': c[2]})
    elif sys.platform == 'darwin':
        try:
            d = json.loads(_rodar(['system_profiler', 'SPDisplaysDataType', '-json'], 15) or '{}')
            for x in d.get('SPDisplaysDataType', []):
                placas.append({'nome': x.get('sppci_model') or x.get('_name') or '', 'vram': 0, 'driver': x.get('spdisplays_metal') or ''})
        except Exception:
            pass
    else:
        for lin in _rodar(['lspci'], 8).splitlines():
            if re.search(r'vga|3d controller|display controller', lin, re.I):
                placas.append({'nome': lin.split(': ', 1)[-1].strip(), 'vram': 0, 'driver': ''})
    for lin in _rodar(['nvidia-smi', '--query-gpu=name,memory.total,driver_version', '--format=csv,noheader,nounits'], 8).splitlines():
        c = [t.strip() for t in lin.split(',')]
        if len(c) >= 3 and c[0]:
            vr = int(c[1]) * 1048576 if c[1].isdigit() else 0
            alvo = next((p for p in placas if p['nome'] and (p['nome'] in c[0] or c[0] in p['nome'])), None)
            if alvo is None:
                alvo = {'nome': c[0], 'vram': vr, 'driver': c[2]}
                placas.append(alvo)
            alvo.update({'vram': vr or alvo['vram'], 'driver': c[2] or alvo['driver'], 'nvidia': True})
    dev = None
    if CV.get('ok') and cv2 is not None:
        try:
            d = cv2.ocl.Device.getDefault()
            dev = {'nome': d.name(), 'fabricante': d.vendorName(), 'memoria': int(d.globalMemSize()), 'gpu': bool(d.type() & cv2.ocl.Device_TYPE_GPU) if hasattr(cv2.ocl, 'Device_TYPE_GPU') else None}
        except Exception:
            dev = None
    return {'placas': placas, 'opencl': dev, 'cv': {k: CV[k] for k in ('ok', 'instalando', 'erro', 'versao', 'opencl', 'usa_opencl')}}


def bench_cv():
    """Compara o OpenCV na CPU e na GPU (OpenCL) com uma foto de teste."""
    if not CV.get('ok') or cv2 is None:
        return {'ok': False, 'erro': 'OpenCV não está instalado.'}
    img = (np.random.RandomState(2).rand(1600, 2400) * 255).astype('uint8')

    def trecho(umat):
        g = cv2.UMat(img) if umat else img
        p = cv2.resize(g, (960, 640), interpolation=cv2.INTER_AREA)
        p = cv2.GaussianBlur(p, (3, 3), 0)
        l = cv2.Laplacian(p, cv2.CV_32F, ksize=1)
        cv2.meanStdDev(l)

    def tempo(umat, n=14):
        trecho(umat)
        t0 = time.time()
        for _ in range(n):
            trecho(umat)
        return (time.time() - t0) / n * 1000
    antes = None
    try:
        antes = cv2.ocl.useOpenCL()
        cv2.ocl.setUseOpenCL(False)
        cpu = tempo(False)
        gpu = None
        if CV.get('opencl'):
            cv2.ocl.setUseOpenCL(True)
            try:
                gpu = tempo(True)
            except Exception:
                gpu = None
        return {'ok': True, 'cpu_ms': round(cpu, 2), 'gpu_ms': round(gpu, 2) if gpu else None, 'opencl': bool(CV.get('opencl')), 'usa_opencl': bool(CV.get('usa_opencl'))}
    except Exception as e:
        return {'ok': False, 'erro': str(e)}
    finally:
        try:
            if antes is not None:
                cv2.ocl.setUseOpenCL(bool(antes))
        except Exception:
            pass


def _cv_carregar():
    """Tenta usar o OpenCV já instalado. Devolve True se está pronto."""
    global cv2, np
    try:
        import importlib
        importlib.invalidate_caches()
        import numpy as _np
        import cv2 as _cv
    except Exception as e:  # noqa
        CV['erro'] = CV['erro'] or ('não instalado (%s)' % e)
        return False
    cv2, np = _cv, _np
    CV['versao'] = getattr(_cv, '__version__', '')
    CV['ok'] = True
    CV['erro'] = ''
    try:
        _cv.setNumThreads(1)          # o servidor já processa várias fotos ao mesmo tempo
        CV['opencl'] = bool(_cv.ocl.haveOpenCL()) and os.environ.get('GESTAO_SEM_OPENCL') != '1'
        if CV['opencl']:
            _cv.ocl.setUseOpenCL(True)
            # confere se a GPU dá o mesmo resultado da CPU antes de usar
            img = (np.random.RandomState(1).rand(240, 320) * 255).astype('uint8')
            a = _cv.Laplacian(img, _cv.CV_32F, ksize=1)
            b = _cv.Laplacian(_cv.UMat(img), _cv.CV_32F, ksize=1).get()
            CV['usa_opencl'] = bool(np.allclose(a, b, atol=1e-3))
    except Exception:
        CV['opencl'] = False
        CV['usa_opencl'] = False
    return True


def cv_instalar_em_segundo_plano(forcar=False):
    if CV['ok'] or CV['instalando']:
        return
    if not forcar and ler_config().get('auto_instalar_opencv') is False:
        return
    CV['instalando'] = True
    CV['erro'] = ''
    print(" OpenCV não encontrado: instalando em segundo plano (só na primeira vez, precisa de internet)…")

    def corre():
        pacotes = ['opencv-python-headless', 'numpy']
        try:
            for extra in ([], ['--user']):
                try:
                    r = subprocess.run([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--quiet'] + extra + pacotes,
                                       capture_output=True, text=True, timeout=1800)
                    if r.returncode == 0 and _cv_carregar():
                        print(" OpenCV instalado e ativo (%s)." % CV['versao'])
                        return
                    if r.returncode == 0:
                        CV['erro'] = 'Instalado, mas é preciso fechar e abrir o programa de novo para ativar.'
                        break
                    CV['erro'] = ((r.stderr or r.stdout or 'falha ao instalar')[-300:]).strip()
                except Exception as e:  # noqa
                    CV['erro'] = str(e)
            print(" Não consegui instalar o OpenCV:", CV['erro'])
        finally:
            CV['instalando'] = False
    threading.Thread(target=corre, daemon=True).start()


def _gira(img, o):
    if o == 2:
        return cv2.flip(img, 1)
    if o == 3:
        return cv2.rotate(img, cv2.ROTATE_180)
    if o == 4:
        return cv2.flip(img, 0)
    if o == 5:
        return np.ascontiguousarray(img.transpose(1, 0, 2))
    if o == 6:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if o == 7:
        return cv2.rotate(np.ascontiguousarray(img.transpose(1, 0, 2)), cv2.ROTATE_180)
    if o == 8:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img


def _reduz(img, lado):
    h, w = img.shape[:2]
    k = min(1.0, lado / max(h, w))
    if k >= 1:
        return img
    return cv2.resize(img, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA)


# ---------- Edição automática de fotos (equilibra a luz e salva em JPG, em uma ou várias resoluções) ----------
ED_JOBS = {}
ED_SAIDA = 'EDITADAS'
# Toque somado ao ajuste automático (sliders da tela; aqui o padrão). Escala do Lightroom: -100 a +100; exposição em EV
ED_PADRAO = {'exposicao': -0.85, 'contraste': 0, 'realces': -3, 'sombras': 0, 'brancos': 2, 'pretos': 0, 'vibracao': 3, 'saturacao': 0,
             'laranja': -1, 'temperatura': 0, 'matiz': 0, 'clareza': 0, 'textura': 0, 'desembacar': 0}


def _exif_zerado(dados):
    """Pega o bloco EXIF do JPEG original (data, câmera, lente...) com a orientação zerada, pois a foto já sai girada."""
    try:
        if dados[:2] != b'\xff\xd8':
            return b''
        i = 2
        while i + 4 <= len(dados) and dados[i] == 0xFF:
            m = dados[i + 1]
            if m == 0xDA:
                break
            n = struct.unpack('>H', dados[i + 2:i + 4])[0]
            if m == 0xE1 and dados[i + 4:i + 10] == b'Exif\x00\x00':
                seg = bytearray(dados[i:i + 2 + n])
                t = 10
                le = bytes(seg[t:t + 2]) == b'II'
                u16 = lambda o: int.from_bytes(seg[o:o + 2], 'little' if le else 'big')
                u32 = lambda o: int.from_bytes(seg[o:o + 4], 'little' if le else 'big')
                ifd = t + u32(t + 4)
                for k in range(u16(ifd)):
                    e = ifd + 2 + k * 12
                    if u16(e) == 0x0112:
                        seg[e + 8:e + 10] = (1).to_bytes(2, 'little' if le else 'big')
                return bytes(seg)
            i += 2 + n
    except Exception:
        pass
    return b''


def _jpeg_com_exif(jpg, exif):
    if not exif or jpg[:2] != b'\xff\xd8':
        return jpg
    pos = 2
    if jpg[2:4] == b'\xff\xe0':
        pos = 4 + struct.unpack('>H', jpg[4:6])[0]
    return jpg[:pos] + exif + jpg[pos:]


RAWPY = {'mod': None, 'tentou': False, 'instalando': False}


def _rawpy():
    if RAWPY['mod'] is None and not RAWPY['tentou']:
        RAWPY['tentou'] = True
        try:
            import rawpy  # noqa
            RAWPY['mod'] = rawpy
        except Exception:  # noqa
            RAWPY['mod'] = None
    return RAWPY['mod']


def rawpy_instalar_em_segundo_plano():
    """Instala o rawpy (LibRaw) uma vez: revela o RAW na resolução inteira. Sem ele, o programa usa a prévia do arquivo."""
    if _rawpy() or RAWPY['instalando'] or ler_config().get('auto_instalar_rawpy') is False or os.environ.get('GESTAO_SEM_INSTALAR') == '1':
        return
    RAWPY['instalando'] = True

    def corre():
        try:
            for extra in ([], ['--user']):
                try:
                    r = subprocess.run([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--quiet'] + extra + ['rawpy'],
                                       capture_output=True, text=True, timeout=1800)
                    if r.returncode == 0:
                        RAWPY['tentou'] = False
                        if _rawpy():
                            print(" rawpy instalado: RAW será revelado na resolução inteira.")
                        return
                except Exception:  # noqa
                    pass
        finally:
            RAWPY['instalando'] = False
    threading.Thread(target=corre, daemon=True).start()


DT = {'cli': None, 'tentou': False, 'trava': threading.Lock()}


def darktable_cli():
    """Acha o darktable-cli (revelação gratuita, melhor cor/ruído). Procura no caminho do sistema e nas pastas de instalação; ou no 'darktable_cli' das configurações."""
    if DT['tentou']:
        return DT['cli']
    DT['tentou'] = True
    cands = []
    cfg = ler_config().get('darktable_cli')
    if cfg:
        cands.append(str(cfg))
    cands += [shutil.which('darktable-cli') or '', shutil.which('darktable-cli.exe') or '']
    for var in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        b = os.environ.get(var)
        if b:
            cands += [os.path.join(b, 'darktable', 'bin', 'darktable-cli.exe'), os.path.join(b, 'Programs', 'darktable', 'bin', 'darktable-cli.exe')]
    cands += ['/usr/bin/darktable-cli', '/usr/local/bin/darktable-cli', '/opt/homebrew/bin/darktable-cli',
              '/Applications/darktable.app/Contents/MacOS/darktable-cli']
    for c in cands:
        if c and os.path.isfile(c):
            DT['cli'] = c
            break
    return DT['cli']


def ed_revela_darktable(f):
    """Revela o RAW com o darktable-cli (perfil de cor da câmera, demosaico e ruído melhores). None se não existir ou falhar.
    Cada chamada usa uma pasta de configuração temporária e banco em memória, para não brigar com o darktable aberto."""
    cli = darktable_cli()
    if not cli:
        return None
    import tempfile
    try:
        with DT['trava'], tempfile.TemporaryDirectory(prefix='gc_dt_') as tmp:
            saida = os.path.join(tmp, 'saida.tif')
            cmd = [cli, str(f), saida, '--hq', 'true', '--core', '--configdir', os.path.join(tmp, 'cfg'), '--library', ':memory:',
                   '--conf', 'plugins/imageio/format/tiff/bpp=16', '--conf', 'plugins/imageio/format/tiff/compress=0',
                   '--conf', 'write_sidecar_files=never']
            kw = {'creationflags': 0x08000000} if os.name == 'nt' else {}
            subprocess.run(cmd, capture_output=True, timeout=600, **kw)
            arq = saida if os.path.isfile(saida) else next((os.path.join(tmp, n) for n in os.listdir(tmp) if n.startswith('saida') and n.endswith('.tif')), '')
            if not arq or not os.path.isfile(arq):
                return None
            dados = np.fromfile(arq, dtype=np.uint8)
            im = cv2.imdecode(dados, cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
            return im
    except Exception:  # noqa
        return None


def ed_revela_raw(f, lado, motor='auto', usado=None):
    """Revela o RAW de verdade. motor: 'darktable', 'rawpy' ou 'auto' (darktable se existir, senão rawpy).
    Se o motor pedido falhar, tenta o outro. None se nenhum estiver disponível (aí vale a prévia do arquivo).
    'usado' (conjunto) recebe o nome do motor que revelou."""
    ordem = ['rawpy', 'darktable'] if motor == 'rawpy' else ['darktable', 'rawpy']
    for m in ordem:
        im = ed_revela_darktable(f) if m == 'darktable' else _ed_revela_rawpy(f)
        if im is not None:
            if usado is not None:
                usado.add(m)
            return im
    return None


def _ed_revela_rawpy(f):
    rp = _rawpy()
    if rp is None:
        return None
    try:
        with rp.imread(str(f)) as r:
            rgb = r.postprocess(use_camera_wb=True, output_bps=8, output_color=rp.ColorSpace.sRGB,
                                highlight_mode=rp.HighlightMode.Blend, half_size=False)
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    except Exception:  # noqa
        return None


ED_CASC = {'f': None, 'tentou': False}


def ed_rostos(img):
    """Acha rostos na cópia pequena (caixas x,y,w,h em pixels). Usa o detector YuNet se o modelo já estiver baixado; senão o clássico do OpenCV; senão nada."""
    try:
        h, w = img.shape[:2]
        pasta = BASE / 'modelos'
        arq = pasta / MODELOS_PES['yunet'][0]
        if PES['det'] is None and arq.is_file() and arq.stat().st_size >= MODELOS_PES['yunet'][1] and hasattr(cv2, 'FaceDetectorYN'):
            with PES['trava']:
                if PES['det'] is None:
                    try:
                        det = cv2.FaceDetectorYN.create(str(arq), '', (320, 320), 0.7, 0.3, 5000)
                        PES['det'] = det
                    except Exception:  # noqa
                        pass
        if PES['det'] is not None:
            with PES['trava']:
                PES['det'].setInputSize((w, h))
                _, rs = PES['det'].detect(img)
            return [tuple(float(v) for v in r[:4]) for r in (rs if rs is not None else []) if float(r[14]) >= 0.8 and r[2] >= 14]
        if not ED_CASC['tentou']:
            ED_CASC['tentou'] = True
            try:
                c = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
                ED_CASC['f'] = c if not c.empty() else None
            except Exception:  # noqa
                ED_CASC['f'] = None
        if ED_CASC['f'] is not None:
            g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            rs = ED_CASC['f'].detectMultiScale(g, 1.1, 6, minSize=(max(20, w // 40), max(20, w // 40)))
            return [tuple(float(v) for v in r) for r in rs]
    except Exception:  # noqa
        pass
    return []


def ed_decodifica(f, lado=0, completo=False, motor='auto', usado=None):
    """Abre a foto já na posição certa. Com lado>0 lê direto em tamanho menor (bem mais rápido).
    RAW: prévia embutida (rápida); com completo=True e o rawpy instalado, revela o RAW inteiro."""
    suf = f.suffix.lower()
    if completo and suf in EXT_RAW:
        im = ed_revela_raw(f, lado, motor, usado)
        if im is not None:
            return im
    if suf in EXT_FOTO:
        dados = np.fromfile(str(f), dtype=np.uint8)
        ori = exif_basico(f)[0]
    else:
        p = previa_jpeg(f)
        if not p:
            raise ValueError('o RAW não tem prévia embutida')
        dados = np.frombuffer(p, np.uint8)
        ori = exif_basico(f)[0]
    flag = cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION
    if lado and dados[:2].tobytes() == b'\xff\xd8':
        dim = _jpeg_dim(dados[:1500000].tobytes())
        if dim:
            m = max(dim)
            fr = 8 if m >= lado * 8 else 4 if m >= lado * 4 else 2 if m >= lado * 2 else 1
            flag = {1: flag, 2: cv2.IMREAD_REDUCED_COLOR_2 | cv2.IMREAD_IGNORE_ORIENTATION,
                    4: cv2.IMREAD_REDUCED_COLOR_4 | cv2.IMREAD_IGNORE_ORIENTATION,
                    8: cv2.IMREAD_REDUCED_COLOR_8 | cv2.IMREAD_IGNORE_ORIENTATION}[fr]
    img = cv2.imdecode(dados, flag)
    if img is None:
        raise ValueError('não consegui abrir a imagem')
    return _gira(img, ori)



# ---------- Calibração com o Lightroom ----------
# Curvas medidas em prints do Lightroom (mesma foto, cada slider em -100 e +100; exposição em -5 e +5 EV).
# Entre 0 e o extremo o efeito é proporcional ao valor do slider.
LR_XL = [i * 100.0 / 32 for i in range(33)]
LR_XC = [i * 80.0 / 32 for i in range(33)]
LR_L = {
    'hi-': [0.0, 3.1, 5.9, 8.9, 11.9, 15.0, 18.0, 21.1, 24.2, 27.2, 30.3, 33.3, 36.3, 39.4, 42.4, 45.3, 48.4, 51.3, 54.3, 57.3, 60.2, 63.0, 65.6, 67.8, 70.1, 72.6, 74.9, 77.8, 81.2, 84.1, 87.6, 93.1, 100.0],
    'hi+': [0.0, 3.1, 6.5, 9.7, 13.0, 16.1, 19.4, 22.5, 25.7, 28.9, 32.0, 35.2, 38.4, 41.6, 44.9, 48.1, 51.3, 54.6, 57.8, 61.1, 64.3, 67.7, 71.2, 75.2, 78.9, 82.6, 86.3, 89.7, 92.5, 95.9, 98.7, 99.9, 100.0],
    'sh-': [0.0, 0.6, 1.4, 2.2, 3.0, 4.3, 6.2, 8.8, 12.1, 16.0, 20.3, 24.6, 28.5, 32.1, 35.8, 39.3, 42.8, 46.3, 50.0, 53.7, 57.4, 61.2, 65.4, 69.9, 73.5, 76.9, 80.2, 83.5, 86.8, 90.1, 93.4, 96.8, 100.0],
    'sh+': [0.0, 19.7, 28.8, 33.1, 35.9, 38.1, 39.9, 41.4, 42.9, 44.4, 45.8, 47.3, 48.9, 50.8, 53.3, 55.9, 58.2, 60.7, 63.2, 65.6, 68.1, 70.5, 72.7, 74.6, 76.9, 79.7, 82.5, 85.4, 88.3, 91.2, 94.0, 97.0, 100.0],
    'wh-': [0.0, 3.1, 6.1, 9.0, 11.9, 15.0, 17.9, 20.9, 23.9, 26.9, 29.9, 32.9, 35.9, 38.8, 41.6, 44.4, 47.2, 50.1, 53.1, 56.1, 58.8, 61.5, 63.9, 66.5, 68.8, 71.1, 73.4, 75.7, 78.0, 80.4, 83.3, 88.2, 100.0],
    'wh+': [0.0, 3.6, 8.1, 12.2, 16.1, 19.9, 23.9, 27.9, 32.0, 36.3, 40.6, 45.2, 49.8, 54.4, 58.9, 63.4, 67.7, 71.7, 75.7, 79.3, 82.9, 86.3, 89.6, 92.4, 95.1, 97.3, 99.0, 99.8, 100.0, 100.0, 100.0, 100.0, 100.0],
    'bl-': [0.0, 0.0, 0.2, 0.4, 0.4, 0.4, 0.7, 1.3, 2.5, 4.6, 7.8, 12.1, 17.0, 21.5, 26.0, 30.3, 34.7, 39.0, 43.3, 47.8, 52.3, 56.7, 61.0, 65.2, 69.3, 73.3, 77.4, 81.1, 85.0, 88.8, 92.4, 96.4, 100.0],
    'bl+': [0.0, 13.5, 19.5, 23.1, 26.1, 28.9, 31.7, 34.4, 37.2, 40.0, 42.8, 45.6, 48.5, 51.3, 54.0, 56.7, 59.3, 61.8, 64.3, 66.7, 69.1, 71.6, 74.0, 76.4, 78.8, 81.3, 83.8, 86.3, 88.9, 91.6, 94.3, 97.1, 100.0],
    'co-': [0.0, 10.7, 17.1, 21.1, 24.3, 27.2, 30.1, 32.7, 35.4, 37.9, 40.3, 42.7, 44.9, 47.0, 49.0, 50.8, 52.6, 54.4, 56.2, 58.1, 60.1, 62.0, 64.1, 66.3, 68.7, 71.1, 73.9, 76.7, 79.8, 83.4, 87.4, 92.8, 100.0],
    'co+': [0.0, 0.4, 0.8, 1.6, 2.6, 4.0, 6.0, 8.6, 11.7, 15.3, 19.3, 23.4, 27.6, 31.9, 36.5, 41.2, 46.3, 51.5, 56.6, 61.4, 66.0, 70.6, 75.0, 79.0, 82.9, 86.4, 89.7, 92.7, 95.2, 97.0, 98.4, 99.3, 100.0],
    'ex-5': [0.0, 0.3, 0.4, 0.4, 0.4, 0.4, 0.4, 0.4, 0.4, 0.4, 0.5, 0.6, 0.8, 0.8, 0.8, 0.8, 1.1, 1.2, 2.0, 2.0, 2.1, 2.4, 2.8, 2.8, 3.1, 3.5, 4.0, 4.7, 5.8, 7.4, 10.6, 15.5, 100.0],
    'ex+5': [0.0, 86.3, 92.7, 95.3, 96.7, 97.7, 98.3, 98.8, 99.2, 99.4, 99.6, 99.8, 99.9, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0],
    'dz-': [0.0, 42.1, 49.3, 54.0, 58.1, 62.0, 65.6, 69.1, 72.2, 74.9, 77.2, 78.8, 80.0, 81.0, 82.2, 83.9, 85.5, 86.9, 88.4, 89.6, 90.9, 92.2, 93.7, 94.9, 95.6, 96.4, 97.0, 97.4, 98.0, 98.4, 98.8, 99.2, 100.0],
    'dz+': [0.0, 0.4, 0.8, 1.3, 1.9, 2.3, 2.7, 3.1, 3.6, 4.3, 5.2, 6.3, 8.0, 10.5, 14.0, 21.2, 27.6, 32.4, 36.4, 39.4, 42.2, 45.3, 48.9, 52.6, 56.2, 60.2, 65.0, 69.2, 75.7, 81.8, 86.8, 94.8, 100.0],
    'rc+': [0.0, 3.7, 5.6, 7.6, 9.6, 11.8, 14.0, 16.5, 19.0, 21.6, 23.9, 26.2, 29.1, 32.1, 35.0, 38.4, 42.6, 47.0, 52.0, 57.0, 61.5, 65.4, 68.9, 71.8, 74.4, 76.7, 79.1, 81.8, 85.5, 88.5, 91.5, 94.5, 100.0],
    'rc-': [0.0, 1.5, 3.3, 5.3, 8.7, 12.5, 16.4, 20.3, 24.2, 28.0, 31.7, 35.1, 38.5, 41.6, 44.8, 48.0, 51.3, 54.4, 57.4, 60.5, 63.6, 66.9, 70.6, 73.7, 76.7, 79.7, 82.6, 85.1, 88.0, 90.6, 93.6, 97.3, 100.0],
    'rv+': [0.0, 3.0, 5.7, 8.3, 10.9, 13.8, 16.7, 19.7, 23.0, 26.5, 30.0, 33.7, 37.3, 40.9, 44.1, 47.4, 50.7, 53.9, 57.0, 59.9, 62.6, 65.1, 67.7, 70.1, 73.0, 76.3, 79.4, 82.3, 85.6, 89.0, 92.0, 96.8, 100.0],
    'rv-': [0.0, 3.5, 6.9, 9.7, 12.3, 14.5, 16.8, 19.1, 21.2, 23.4, 25.7, 27.8, 30.1, 32.7, 35.5, 38.5, 41.4, 43.8, 46.9, 50.4, 54.4, 58.1, 62.5, 67.1, 70.8, 75.1, 79.1, 82.7, 86.5, 90.6, 94.5, 97.4, 100.0],
}
LR_C = {
    'vi-': [0.0, 0.0, 0.0, 1.0, 1.0, 1.4, 2.0, 2.2, 2.6, 3.6, 4.3, 5.2, 5.7, 6.1, 6.6, 7.1, 7.5, 8.0, 8.5, 8.9, 9.4, 9.9, 10.4, 10.8, 11.3, 11.8, 12.2, 12.7, 13.2, 13.7, 14.1, 14.6, 15.1],
    'vi+': [0.0, 4.3, 9.1, 15.5, 20.4, 25.0, 28.3, 31.5, 35.7, 40.7, 45.7, 54.2, 59.1, 64.0, 69.0, 73.9, 78.8, 83.7, 88.7, 93.6, 98.5, 103.4, 108.3, 113.3, 118.2, 123.1, 128.1, 133.0, 137.9, 142.8, 147.8, 152.7, 157.6],
    'sa-': [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.2, 1.3, 1.4, 1.5, 1.6, 1.8, 1.9, 2.0, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.9, 3.0, 3.1, 3.2, 3.3, 3.4, 3.5],
    'sa+': [0.0, 4.9, 8.1, 12.8, 17.2, 22.7, 29.1, 36.1, 45.5, 54.4, 63.7, 72.1, 78.7, 85.2, 91.8, 98.3, 104.9, 111.4, 118.0, 124.5, 131.1, 137.6, 144.2, 150.7, 157.3, 163.8, 170.4, 177.0, 183.5, 190.1, 196.6, 203.2, 209.7],
    'dzc-': [0.0, 0.0, 0.1, 1.0, 1.2, 1.8, 2.1, 2.2, 3.2, 4.5, 5.4, 5.7, 6.2, 6.8, 7.3, 7.8, 8.3, 8.8, 9.4, 9.9, 10.4, 10.9, 11.4, 12.0, 12.5, 13.0, 13.5, 14.1, 14.6, 15.1, 15.6, 16.1, 16.6],
    'dzc+': [0.0, 3.6, 9.4, 18.3, 23.1, 26.3, 28.6, 30.5, 33.0, 39.2, 48.4, 57.5, 62.7, 67.9, 73.1, 78.3, 83.6, 88.8, 94.0, 99.2, 104.5, 109.7, 114.9, 120.1, 125.4, 130.6, 135.8, 141.0, 146.2, 151.5, 156.7, 161.9, 167.2],
}
LR_TEMP = {'-': (-0.395, 4.205), '+': (0.817, -1.054)}    # ganhos (log, R e B relativos ao G) em temperatura 1500 K / 50000 K
LR_TINT = {'-': (-0.774, -1.21), '+': (0.618, 1.363)}       # idem, matiz -150 / +150 (com a luminosidade preservada)


def _lr_delta(nome, v, escala=100.0):
    """Curva L->L' (0..100) do slider `nome` com valor v. Devolve None se o slider está zerado."""
    if abs(v) < 0.01:
        return None
    k = nome + ('+' if v > 0 else '-')
    s = min(1.0, abs(v) / escala)
    return np.asarray(LR_XL) + s * (np.asarray(LR_L[k], dtype=np.float64) - LR_XL)


def lr_curva_tons(c):
    """Junta exposição, brancos/pretos, contraste, realces/sombras e desembaçar numa tabela de 256 níveis (ou None)."""
    etapas = []
    ev = float(c.get('ex', 0))
    if abs(ev) > 0.005:
        k = 'ex+5' if ev > 0 else 'ex-5'
        etapas.append(np.asarray(LR_XL) + min(1.0, abs(ev) / 5.0) * (np.asarray(LR_L[k], dtype=np.float64) - LR_XL))
    for nome, ch in (('wh', 'bra'), ('bl', 'pre'), ('co', 'con'), ('hi', 'rea'), ('sh', 'som')):
        d = _lr_delta(nome, float(c.get(ch, 0)))
        if d is not None:
            etapas.append(d)
    d = _lr_delta('dz', float(c.get('dez', 0)))
    if d is not None:
        etapas.append(d)
    if not etapas:
        return None
    y = np.arange(256, dtype=np.float64) / 255.0 * 100.0
    for e in etapas:
        y = np.interp(y, np.asarray(LR_XL), e)
    return np.clip(y / 100.0 * 255.0 + 0.5, 0, 255).astype(np.uint8)


def lr_curva_croma(c):
    """Lista de curvas de croma (|a,b| -> |a,b|') para vibração, saturação e desembaçar."""
    out = []
    for nome, ch in (('vi', 'vib'), ('sa', 'sat'), ('dzc', 'dez')):
        v = float(c.get(ch, 0))
        if abs(v) < 0.01:
            continue
        k = nome + ('+' if v > 0 else '-')
        s = min(1.0, abs(v) / 100.0)
        out.append(np.asarray(LR_XC) + s * (np.asarray(LR_C[k], dtype=np.float64) - LR_XC))
    return out


def lr_balanco(img, c, forca_neutra=True):
    """Temperatura e matiz como ganhos na luz linear (como o Lightroom). img BGR uint8."""
    t, m = float(c.get('temp', 0)), float(c.get('tint', 0))
    if abs(t) < 0.01 and abs(m) < 0.01:
        return img
    lg = np.zeros(3)     # log do ganho em R, G, B
    if abs(t) >= 0.01:
        a, b = LR_TEMP['-' if t < 0 else '+']
        s = min(1.0, abs(t) / 100.0)
        lg += np.array([a * s, 0.0, b * s])
    ng = np.zeros(3)
    if abs(m) >= 0.01:
        a, b = LR_TINT['-' if m < 0 else '+']
        s = min(1.0, abs(m) / 150.0)
        ng = np.array([a * s, 0.0, b * s])
    f = img.astype(np.float32) / 255.0
    lin = np.where(f <= 0.04045, f / 12.92, ((f + 0.055) / 1.055) ** 2.4).astype(np.float32)
    w = np.array([0.0722, 0.7152, 0.2126], dtype=np.float32)      # BGR
    g = np.exp(lg + ng)[::-1].astype(np.float32)                    # R,G,B -> B,G,R
    if abs(m) >= 0.01:        # o matiz preserva a luminosidade (como o Lightroom); a temperatura não
        gm = np.exp(ng)[::-1].astype(np.float32)
        y0 = float((lin * w).sum(2).mean())
        y1 = float((lin * gm * w).sum(2).mean())
        g = g * np.float32(y0 / max(y1, 1e-6))
    lin = np.clip(lin * g, 0, 1)
    f = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)
    return np.clip(f * 255.0 + 0.5, 0, 255).astype(np.uint8)


def lr_local(L, c, esc):
    """Textura, clareza e desembaçar (parte local). L float32 em 0..255; esc = largura da foto / 966."""
    tx, cl = float(c.get('tex', 0)), float(c.get('cla', 0))
    if abs(tx) >= 0.01:
        s = min(1.0, abs(tx) / 100.0)
        if tx > 0:
            L = L + 0.3 * s * (L - cv2.GaussianBlur(L, (0, 0), 2.5 * esc))
        else:
            L = L + 0.2 * s * (cv2.GaussianBlur(L, (0, 0), 3.5 * esc) - L)
    if abs(cl) >= 0.01:
        s = min(1.0, abs(cl) / 100.0)
        bl = cv2.GaussianBlur(L, (0, 0), 14 * esc)
        L = L + (0.5 * s * (L - bl) if cl > 0 else 0.4 * s * (bl - L))
    dz = float(c.get('dez', 0))
    if abs(dz) >= 0.01:
        s = min(1.0, abs(dz) / 100.0)
        if dz > 0:
            L = L + 0.2 * s * (L - cv2.GaussianBlur(L, (0, 0), 45 * esc))
        else:
            L = L + 1.0 * s * (cv2.GaussianBlur(L, (0, 0), 4 * esc) - L)
    return L


def lr_curva_resto(c):
    """Ajuste fino de luminosidade que o Lightroom faz junto com clareza e vibração (medido nos prints)."""
    etapas = []
    for nome, ch in (('rc', 'cla'), ('rv', 'vib')):
        v = float(c.get(ch, 0))
        k = nome + ('+' if v > 0 else '-')
        if abs(v) >= 0.01 and k in LR_L:
            etapas.append(np.asarray(LR_XL) + min(1.0, abs(v) / 100.0) * (np.asarray(LR_L[k], dtype=np.float64) - np.asarray(LR_XL)))
    if not etapas:
        return None
    y = np.arange(256, dtype=np.float64) / 255.0 * 100.0
    for e in etapas:
        y = np.interp(y, np.asarray(LR_XL), e)
    return np.clip(y / 100.0 * 255.0 + 0.5, 0, 255).astype(np.uint8)


def ed_ajustes(o):
    """Os controles de 'toque' (sliders), somados ao automático. Faltou algum? vale o padrão."""
    aj = dict(ED_PADRAO)
    for k, v in (o.get('aj') or {}).items():
        if k in aj:
            try:
                aj[k] = float(v)
            except (TypeError, ValueError):
                pass
    return aj


def ed_parametros(peq, o):
    """Mede a foto (numa cópia pequena) e decide quanto corrigir, sozinho; depois soma o toque dos sliders.
    A mesma decisão vale para todas as resoluções."""
    f = max(0.0, min(100.0, float(o.get('forca', 80)))) / 100.0
    aj = ed_ajustes(o)
    lab = cv2.cvtColor(peq, cv2.COLOR_BGR2LAB)
    L = lab[:, :, 0]
    h, w = L.shape
    cdf = np.cumsum(np.bincount(L.ravel(), minlength=256).astype(np.float64))
    cdf /= cdf[-1]
    pct = lambda q: int(np.searchsorted(cdf, q))
    lo, hi, med = pct(0.003), pct(0.997), pct(0.5)
    escuro = float((L < 50).mean())
    claro = float((L > 235).mean())
    x = np.arange(256, dtype=np.float64) / 255.0
    info = []
    # 1) pontos de preto e branco (pretos/brancos dos sliders somam aqui)
    bp = min(lo, 40) * f
    wp = 255 - (255 - max(hi, 215)) * f
    esc = max(30.0, wp - bp)
    y = np.clip((x * 255 - bp) / esc, 0, 1)
    # 2) exposição: mede pelos ROSTOS quando existem (é o que importa no casamento); senão pela foto toda
    g = 1.0
    rostos = []
    if o.get('luz', True):
        m = float(np.clip((med - bp) / esc, 0.04, 0.96))
        gmin = 0.95 if escuro > 0.35 else 0.88      # cena escura de propósito (luz baixa, fundo escuro): mantém o clima
        g_glob = float(np.clip(np.log(0.44) / np.log(m), gmin, 1.18))
        g = g_glob
        rostos = ed_rostos(peq)
        vals = []
        for (fx, fy, fw, fh) in rostos:
            x0, x1 = int(max(0, fx + fw * 0.2)), int(min(w, fx + fw * 0.8))
            y0, y1 = int(max(0, fy + fh * 0.3)), int(min(h, fy + fh * 0.85))
            if x1 - x0 > 3 and y1 - y0 > 3:
                vals.append(float(np.median(L[y0:y1, x0:x1])))
        if vals:
            fl = float(np.median(vals))
            mf = float(np.clip((fl - bp) / esc, 0.04, 0.96))
            # pele: não clareia além do natural (pele escura continua escura), só corrige o que está claramente escuro ou estourado
            alvo = float(np.clip(mf, 0.40, 0.66))
            g_face = float(np.clip(np.log(alvo) / np.log(mf), 0.8, 1.2))
            g = 0.35 * g_glob + 0.65 * g_face
            info.append('%d rosto(s)' % len(vals))
        if g < 1:   # com muito branco/realce na foto, não clareia (senão estoura)
            g = 1 - (1 - g) * float(np.clip(1 - claro * 5, 0.4, 1))
        g = 1 + (g - 1) * f
    ev = float(o.get('brilho', 0)) / 100.0
    g *= 2 ** (-ev * 0.8)
    g = float(np.clip(g, 0.45, 2.2))
    y = y ** g
    if abs(g - 1) > 0.03:
        info.append('luz ' + ('+' if g < 1 else '−') + '%d%%' % round(abs(1 - g) * 100))
    # 3) contraste: automático (curva em S) + slider
    c = 0.0
    if o.get('contraste', True):
        c = 0.55 * f * float(np.clip((235 - (hi - lo)) / 120.0, 0.45, 1))
    c = float(np.clip(c, -0.6, 1.0))
    y = y + c * (y * y * (3 - 2 * y) - y)
    if abs(c) > 0.04:
        info.append('contraste %+d%%' % round(c * 100))
    if claro > 0.02 and o.get('sombras', True):      # ombro nos realces: segura o que está perto de estourar (vestido branco)
        k = float(np.clip(claro * 8, 0, 0.8)) * f
        t = np.clip((y - 0.8) / 0.2, 0, 1)
        y = np.where(y > 0.8, 0.8 + 0.2 * t ** (1 + k), y)
        info.append('realces protegidos')
    lut = np.clip(y * 255 + 0.5, 0, 255).astype(np.uint8)
    # 4) sombras e realces (local): automático + sliders; preto de verdade continua preto
    sa = ha = 0.0
    if o.get('sombras', True):
        sa = float(np.clip(0.04 + 0.35 * escuro, 0, 0.22)) * f
        ha = float(np.clip(0.05 + 3.0 * claro, 0, 0.4)) * f
    sa_u = ha_u = 0.0                    # sliders de sombras/realces agora seguem as curvas do Lightroom (lr_curva_tons)
    sa_auto, ha_auto = sa, ha
    sa += sa_u
    ha += ha_u
    if abs(sa) > 0.05:
        info.append('sombras %+d%%' % round(sa * 100))
    if abs(ha) > 0.05:
        info.append('realces %+d%%' % round(-ha * 100))
    lut3 = None
    if abs(sa_u) > 0.002 or abs(ha_u) > 0.002:
        t = np.arange(256, dtype=np.float32) / 255.0
        msh = np.clip((0.5 - t) / 0.5, 0, 1) ** 1.3        # quanto cada tom é "sombra"
        mhl = np.clip((t - 0.5) / 0.5, 0, 1) ** 1.3        # quanto cada tom é "realce"
        n3 = t + 0.5 * sa_u * msh * np.clip(t * 8, 0, 1) * (1 - t) - 0.6 * ha_u * mhl * t
        lut3 = np.clip(n3 * 255 + 0.5, 0, 255).astype(np.uint8)
    lut2 = None
    sa, ha = sa_auto, ha_auto
    if abs(sa) > 0.005 or abs(ha) > 0.005:
        v = np.arange(256, dtype=np.float32) / 255.0
        B, T = np.meshgrid(v, v, indexing='ij')           # B = vizinhança, T = tom do pixel
        sh = np.clip((0.55 - B) / 0.55, 0, 1) ** 1.5
        hl = np.clip((B - 0.55) / 0.45, 0, 1) ** 1.5
        N = T + 0.5 * sa * sh * np.clip(T * 8, 0, 1) * (1 - T) - 0.6 * ha * hl * T
        lut2 = np.clip(N * 255 + 0.5, 0, 255).astype(np.uint8).ravel()
    sa, ha = sa_auto + sa_u, ha_auto + ha_u
    # 5) cor: tira dominante só quando as partes que deveriam ser neutras (branco, cinza) estão coloridas
    shift = None
    if o.get('cor', True):
        a_ = lab[:, :, 1].astype(np.float32) - 128
        b_ = lab[:, :, 2].astype(np.float32) - 128
        neutro = (L > 165) & (np.hypot(a_, b_) < 16)
        if neutro.mean() > 0.02:
            da, db = float(np.median(a_[neutro])), float(np.median(b_[neutro]))
            da = float(np.clip(da, -6, 6)) * 0.5 * f
            db = float(np.clip(db, -14, 14)) * 0.5 * f
            if max(abs(da), abs(db)) > 1.5:
                shift = (da, db)
                info.append('cor equilibrada')
    # temperatura e matiz manuais (sliders): valem para a foto toda
    man = (0.0, 0.0)
    if abs(aj['temperatura']) > 0 or abs(aj['matiz']) > 0:
        info.append('temp %+d / matiz %+d' % (round(aj['temperatura']), round(aj['matiz'])))
    vpt = (0.35 * f * 70 if o.get('vibracao', True) else 0.0)     # vibração automática em pontos; o slider segue as curvas do Lightroom
    vib = float(np.clip(vpt / 70.0, -1.0, 1.4))
    lv = None
    if abs(vib) > 0.01:
        d = np.arange(256, dtype=np.float32) - 128
        ad = np.abs(d)   # não mexe no quase-neutro (branco, cinza): senão o branco amarelado ficaria mais amarelo
        fat = 1 + vib * np.clip((ad - 5) / 15.0, 0, 1) * np.clip(1 - ad / 70.0, 0, 1)
        lv = np.clip(128 + d * fat + 0.5, 0, 255).astype(np.uint8)
        info.append('vibração %+d' % round(vpt))
    clar = float(np.clip((0.22 * f if o.get('contraste', True) else 0.0), 0, 0.6))
    cal = {'ex': aj['exposicao'], 'con': aj['contraste'], 'rea': aj['realces'], 'som': aj['sombras'], 'bra': aj['brancos'], 'pre': aj['pretos'],
           'temp': aj['temperatura'], 'tint': aj['matiz'], 'vib': aj['vibracao'], 'sat': aj['saturacao'], 'cla': aj['clareza'],
           'tex': aj['textura'], 'dez': aj['desembacar']}
    cl = lambda v, a=-100, b=100: float(np.clip(v, a, b))
    lr = {'exp': float(np.clip(2.53 * (1 - g), -4, 4)) + aj['exposicao'], 'con': cl(c * 80 + aj['contraste']), 'hi': cl(-ha * 140 + aj['realces']),
          'sh': cl(sa * 160 + aj['sombras']), 'vib': cl(vpt + aj['vibracao']), 'cla': cl(clar * 50 + aj['clareza']),
          'temp': (-shift[1] * 3 if shift else 0.0) + aj['temperatura'], 'tint': (-shift[0] * 3 if shift else 0.0) + aj['matiz'],
          'bra': aj['brancos'], 'pre': aj['pretos'], 'sat': aj['saturacao'], 'lar': aj['laranja'], 'tex': aj['textura'], 'dez': aj['desembacar']}
    return {'lr': lr, 'lut': lut, 'lut2': lut2, 'lut3': lut3, 'shift': shift, 'man': man, 'vib': lv, 'sat': 0, 'laranja': aj['laranja'],
            'cden': (1.4 if (sa > 0.1 or escuro > 0.3) else 0.0), 'clar': clar, 'cal': cal, 'info': ' · '.join(info) or 'já estava equilibrada'}


def ed_aplica(img, p):
    cal = p.get('cal') or {}
    img = lr_balanco(img, cal)
    esc = max(img.shape[:2]) / 966.0
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    L, A, B = cv2.split(lab)
    L0 = L
    L = cv2.LUT(L, p['lut'])
    if p['lut2'] is not None:
        h, w = L.shape
        peq = cv2.resize(L, (max(8, w // 8), max(8, h // 8)), interpolation=cv2.INTER_AREA)
        peq = cv2.GaussianBlur(peq, (0, 0), max(3.0, min(peq.shape) / 6.0))
        viz = cv2.resize(peq, (w, h), interpolation=cv2.INTER_LINEAR)
        L = np.take(p['lut2'], viz.astype(np.uint16) * 256 + L)
    if p.get('lut3') is not None:
        L = cv2.LUT(L, p['lut3'])
    lt = lr_curva_tons(cal)
    Lpre = L
    if lt is not None:
        L = cv2.LUT(L, lt)
    # ao clarear, a cor acompanha (senão a foto fica acinzentada); ao escurecer, não mexe
    r = np.clip(L.astype(np.float32) / np.maximum(L0, 8).astype(np.float32), 1.0, 2.2)
    if float(r.mean()) > 1.005:
        r = np.power(r, 0.75)
        A = np.clip((A.astype(np.float32) - 128) * r + 128.5, 0, 255).astype(np.uint8)
        B = np.clip((B.astype(np.float32) - 128) * r + 128.5, 0, 255).astype(np.uint8)
    if p['clar'] > 0.01:      # contraste local suave (textura de pele, folhas, tecido) sem exagero
        L = cv2.addWeighted(L, 1 - p['clar'], cv2.createCLAHE(clipLimit=1.6, tileGridSize=(6, 6)).apply(L), p['clar'], 0)
    if lt is not None:        # cor some perto do preto e do branco (exposição extrema, desembaçar...): o croma acompanha a luminosidade
        gf = lambda x: np.clip(np.minimum(x, 255 - x) / 40.0, 0, 1)
        kf = np.minimum(1.0, gf(L.astype(np.float32)) / np.maximum(gf(Lpre.astype(np.float32)), 0.05))
        if float(kf.min()) < 0.999:
            A = np.clip((A.astype(np.float32) - 128) * kf + 128.5, 0, 255).astype(np.uint8)
            B = np.clip((B.astype(np.float32) - 128) * kf + 128.5, 0, 255).astype(np.uint8)
    if cal.get('tex') or cal.get('cla') or cal.get('dez'):
        L = np.clip(lr_local(L.astype(np.float32), cal, esc) + 0.5, 0, 255).astype(np.uint8)
    lres = lr_curva_resto(cal)
    if lres is not None:
        L = cv2.LUT(L, lres)
    if p['cden']:             # o ruído de cor aparece quando se clareia a sombra: suaviza só a cor, não o detalhe
        k = max(0.8, p['cden'] * max(L.shape) / 3000.0)
        A, B = cv2.GaussianBlur(A, (0, 0), k), cv2.GaussianBlur(B, (0, 0), k)
    ma, mb = p['man']
    if p['shift'] is not None or ma or mb:
        Af, Bf = A.astype(np.float32) - 128, B.astype(np.float32) - 128
        if p['shift'] is not None:
            # a correção age mais no neutro (branco, cinza) e pouco nas cores fortes (pele, parede, vestido colorido)
            da, db = p['shift']
            w = np.clip(1.15 - cv2.magnitude(Af, Bf) / 32.0, 0.15, 1.0)
            Af, Bf = Af - da * w, Bf - db * w
        Af, Bf = Af - ma, Bf - mb
        A = np.clip(Af + 128.5, 0, 255).astype(np.uint8)
        B = np.clip(Bf + 128.5, 0, 255).astype(np.uint8)
    if p['vib'] is not None:
        A, B = cv2.LUT(A, p['vib']), cv2.LUT(B, p['vib'])
    for cur in lr_curva_croma(cal):
        Af, Bf = A.astype(np.float32) - 128, B.astype(np.float32) - 128
        mag = cv2.magnitude(Af, Bf)
        nov = np.interp(mag, np.asarray(LR_XC), cur).astype(np.float32)
        k = np.where(mag > LR_XC[-1], np.float32(cur[-1] / LR_XC[-1]), nov / np.maximum(mag, 1e-3))
        A = np.clip(Af * k + 128.5, 0, 255).astype(np.uint8)
        B = np.clip(Bf * k + 128.5, 0, 255).astype(np.uint8)
    if p['sat'] or p['laranja']:
        Af, Bf = A.astype(np.float32) - 128, B.astype(np.float32) - 128
        k = np.float32(1 + p['sat'] / 100.0)
        if p['laranja']:   # saturação só do laranja (pele, madeira, vestido laranja): direção ~62 graus no plano de cor
            mag = cv2.magnitude(Af, Bf)
            cosd = (Af * 0.4695 + Bf * 0.8829) / np.maximum(mag, 1e-3)
            k = k + (p['laranja'] / 100.0) * np.clip((cosd - 0.766) / (1 - 0.766), 0, 1)
        ru = np.random.default_rng(1).random((2,) + A.shape, dtype=np.float32)   # arredondamento com ruído: pontos pequenos não somem
        A = np.clip(np.floor(Af * k + 128 + ru[0]), 0, 255).astype(np.uint8)
        B = np.clip(np.floor(Bf * k + 128 + ru[1]), 0, 255).astype(np.uint8)
    return cv2.cvtColor(cv2.merge([L, A, B]), cv2.COLOR_LAB2BGR)


def ed_nitidez(img, n):
    if not n:
        return img
    q = 0.35 if int(n) == 1 else 0.7
    borrado = cv2.GaussianBlur(img, (0, 0), 0.8 + max(img.shape[:2]) / 4000.0)
    return cv2.addWeighted(img, 1 + q, borrado, -q, 0)


def ed_redimensiona(img, lado):
    return _reduz(img, lado) if lado else img


def _ed_lados(v):
    out = []
    for x in v or []:
        try:
            n = int(x)
        except (TypeError, ValueError):
            continue
        if n == 0 or 200 <= n <= 20000:
            if n not in out:
                out.append(n)
    if not out:
        raise ValueError('Escolha pelo menos uma resolução.')
    return out


def ed_nome_lado(lado):
    return 'Original' if not lado else '%dpx' % lado


def ed_previa(f, lado, original, opc):
    """JPEG para a tela: a foto como está (original=True) ou já editada. Devolve (bytes, texto do ajuste)."""
    img = _reduz(ed_decodifica(f, lado), lado)
    info = ''
    if not original:
        p = ed_parametros(_reduz(img, 800), opc)
        info = p['info']
        img = ed_aplica(img, p)
    ok, enc = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 88 if lado > 500 else 80])
    return enc.tobytes(), info


def ed_xmp_lightroom(f, p):
    """Cria/atualiza o arquivo .xmp ao lado da foto com os ajustes automáticos para o Lightroom abrir já corrigida.
    Mantém a cor (rótulo) que a Curadoria tenha gravado. Em RAW o balanço de branco do Lightroom é em Kelvin, então não vai."""
    lr = p['lr']
    dest = f.with_suffix('.xmp')
    rotulo = ''
    if dest.is_file():
        try:
            m = re.search(r'xmp:Label="([^"]*)"', dest.read_text('utf-8', errors='ignore'))
            rotulo = m.group(1) if m else ''
        except OSError:
            pass
    sg = lambda v, d=0: ('%+.2f' % v) if d else ('%+d' % round(v))
    attrs = [('Exposure2012', sg(lr['exp'], 2)), ('Contrast2012', sg(lr['con'])), ('Highlights2012', sg(lr['hi'])),
             ('Shadows2012', sg(lr['sh'])), ('Whites2012', sg(lr['bra'])), ('Blacks2012', sg(lr['pre'])), ('Vibrance', sg(lr['vib'])),
             ('Saturation', sg(lr['sat'])), ('SaturationAdjustmentOrange', sg(lr['lar'])), ('Clarity2012', sg(lr['cla'])), ('Texture', sg(lr['tex'])), ('Dehaze', sg(lr['dez']))]
    if f.suffix.lower() not in EXT_RAW and (abs(lr['temp']) >= 1 or abs(lr['tint']) >= 1):
        attrs += [('WhiteBalance', 'Custom'), ('Temperature', sg(max(-100, min(100, lr['temp'])))), ('Tint', sg(max(-100, min(100, lr['tint']))))]
    corpo = ''.join('   crs:%s="%s"\n' % kv for kv in attrs)
    txt = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
           '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Luiz Paulo Fotografia">\n'
           ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
           '  <rdf:Description rdf:about=""\n'
           '   xmlns:xmp="http://ns.adobe.com/xap/1.0/"\n'
           '   xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"\n'
           + ('   xmp:Label="%s"\n' % rotulo if rotulo else '') +
           '   crs:Version="15.0"\n   crs:ProcessVersion="11.0"\n   crs:HasSettings="True"\n' + corpo.rstrip('\n') + '/>\n'
           ' </rdf:RDF>\n</x:xmpmeta>\n<?xpacket end="w"?>\n')
    dest.write_text(txt, 'utf-8')


def ed_processa_foto(f, saida, lados, opc, qual, nit, substituir, usados, trava, gerar_jpg=True, gerar_xmp=False, motores=None):
    img = ed_decodifica(f, (0 if 0 in lados else max(lados)) if gerar_jpg else 800, completo=gerar_jpg,
                        motor=str(opc.get('motor') or ler_config().get('motor_raw') or 'auto'), usado=motores)
    p = ed_parametros(_reduz(img, 800), opc)
    xm = 0
    if gerar_xmp:
        ed_xmp_lightroom(f, p)
        xm = 1
    if not gerar_jpg:
        return 0, xm
    exif = b''
    if f.suffix.lower() in ('.jpg', '.jpeg'):
        with open(f, 'rb') as a:
            exif = _exif_zerado(a.read(200000))
    n = 0
    for lado in lados:
        im = ed_aplica(ed_redimensiona(img, lado), p)
        im = ed_nitidez(im, nit if lado else min(nit, 1))
        ok, enc = cv2.imencode('.jpg', im, [cv2.IMWRITE_JPEG_QUALITY, qual, cv2.IMWRITE_JPEG_OPTIMIZE, 1])
        if not ok:
            raise ValueError('não consegui salvar o JPG')
        pasta = saida / ed_nome_lado(lado)
        pasta.mkdir(parents=True, exist_ok=True)
        with trava:
            dest = pasta / (f.stem + '.jpg')
            if dest in usados or (dest.exists() and not substituir):
                dest = _livre(dest)
            usados.add(dest)
        dest.write_bytes(_jpeg_com_exif(enc.tobytes(), exif))
        n += 1
    return n, xm


def ed_iniciar(d):
    if not CV['ok']:
        raise ValueError('O OpenCV ainda não está instalado. Abra Configurações > IA e motores.')
    base = pasta_do_cliente(d.get('pasta'))
    alvo = pasta_fotos(base, d.get('sub') or '')
    nomes = [nome_seguro(n) for n in (d.get('nomes') or [])]
    arqs = [alvo / n for n in nomes if n and (alvo / n).suffix.lower() in (EXT_FOTO | EXT_RAW) and (alvo / n).is_file()]
    if not arqs:
        raise ValueError('Nenhuma foto para editar.')
    gerar_jpg = d.get('gerar_jpg', True) is not False
    gerar_xmp = bool(d.get('gerar_xmp', False))
    if not (gerar_jpg or gerar_xmp):
        raise ValueError('Marque o que gerar: JPG, arquivo do Lightroom ou os dois.')
    lados = _ed_lados(d.get('lados')) if gerar_jpg else [0]
    qual = int(max(60, min(100, int(d.get('qualidade', 92)))))
    nit = int(max(0, min(2, int(d.get('nitidez', 1)))))
    opc = dict(d.get('opc') or {})
    if d.get('motor') in ('auto', 'rawpy', 'darktable'):
        opc['motor'] = d['motor']
    saida = alvo / ED_SAIDA
    jid = uuid.uuid4().hex[:10]
    job = {'id': jid, 'total': len(arqs), 'feitas': 0, 'arquivos': 0, 'xmps': 0, 'erros': [], 'estado': 'rodando',
           'saida': str(saida if gerar_jpg else alvo), 'parar': False, 'atual': '', 'ini': time.time(), 'lados': [ed_nome_lado(x) for x in lados] if gerar_jpg else [], 'gerar_jpg': gerar_jpg, 'motores': []}
    motores = set()
    for k in list(ED_JOBS):
        if len(ED_JOBS) > 4 and ED_JOBS[k]['estado'] != 'rodando':
            del ED_JOBS[k]
    ED_JOBS[jid] = job
    usados, trava = set(), threading.Lock()
    substituir = bool(d.get('substituir', True))

    def um(f):
        if job['parar']:
            return
        job['atual'] = f.name
        try:
            n, xm = ed_processa_foto(f, saida, lados, opc, qual, nit, substituir, usados, trava, gerar_jpg, gerar_xmp, motores)
            job['motores'] = sorted(motores)
            job['arquivos'] += n
            job['xmps'] += xm
        except Exception as e:  # noqa
            job['erros'].append('%s: %s' % (f.name, e))
        job['feitas'] += 1

    def corre():
        from concurrent.futures import ThreadPoolExecutor
        try:
            with ThreadPoolExecutor(max(1, min(3, (os.cpu_count() or 2) // 2))) as ex:
                list(ex.map(um, arqs))
        finally:
            job['estado'] = 'parado' if job['parar'] else 'pronto'
            job['seg'] = round(time.time() - job['ini'], 1)
    threading.Thread(target=corre, daemon=True).start()
    return {'id': jid, 'total': len(arqs), 'saida': str(saida)}


def ed_status(jid):
    j = ED_JOBS.get(jid)
    if not j:
        raise ValueError('Trabalho não encontrado.')
    return {k: j.get(k) for k in ('id', 'total', 'feitas', 'arquivos', 'xmps', 'gerar_jpg', 'erros', 'estado', 'saida', 'atual', 'seg', 'lados', 'motores')}


# ---------- Reconhecimento de pessoas (YuNet detecta, SFace identifica; modelos do OpenCV Zoo) ----------
MODELOS_PES = {
    'yunet': ('face_detection_yunet_2023mar.onnx', 100000, [
        'https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx',
        'https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx',
        'https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx']),
    'sface': ('face_recognition_sface_2021dec.onnx', 20000000, [
        'https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx',
        'https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx',
        'https://huggingface.co/opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx']),
}
PES = {'det': None, 'rec': None, 'trava': threading.Lock(), 'erro': ''}


def pessoas_preparar():
    """Baixa (uma vez) os 2 modelos para a pasta 'modelos' e carrega. Devolve texto de erro ou ''."""
    with PES['trava']:
        if PES['det'] is not None and PES['rec'] is not None:
            return ''
        if not CV['ok']:
            return 'OpenCV não está disponível'
        if not (hasattr(cv2, 'FaceDetectorYN') and hasattr(cv2, 'FaceRecognizerSF')):
            return 'Esta versão do OpenCV não tem reconhecimento de rosto (precisa do 4.5.4 ou mais novo)'
        pasta = BASE / 'modelos'
        pasta.mkdir(exist_ok=True)
        for chave, (nome, minimo, urls) in MODELOS_PES.items():
            dest = pasta / nome
            if dest.is_file() and dest.stat().st_size >= minimo:
                continue
            ok = False
            for u in urls:
                try:
                    tmp = dest.with_suffix('.baixando')
                    req = urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'})
                    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, 'wb') as o:
                        shutil.copyfileobj(r, o)
                    if tmp.stat().st_size >= minimo:
                        tmp.replace(dest)
                        ok = True
                        break
                    tmp.unlink()
                except Exception:  # noqa
                    try:
                        tmp.unlink()
                    except Exception:  # noqa
                        pass
            if not ok:
                return ('Não consegui baixar o modelo %s. Baixe o arquivo "%s" (OpenCV Zoo) e coloque na pasta: %s' % (chave, nome, pasta))
        try:
            PES['det'] = cv2.FaceDetectorYN.create(str(pasta / MODELOS_PES['yunet'][0]), '', (320, 320), 0.7, 0.3, 5000)
            PES['rec'] = cv2.FaceRecognizerSF.create(str(pasta / MODELOS_PES['sface'][0]), '')
        except Exception as e:  # noqa
            PES['det'] = PES['rec'] = None
            return 'Falha ao carregar os modelos: ' + str(e)
        return ''


def cv_pessoas(f):
    """Acha os rostos da foto e devolve para cada um: caixa (0 a 1), assinatura (128 números, base64) e miniatura."""
    erro = pessoas_preparar()
    if erro:
        raise ValueError(erro)
    dados = previa_jpeg(f)
    if not dados:
        raise ValueError('sem prévia dentro do arquivo')
    ori = exif_basico(f)[0]
    dim = _jpeg_dim(dados) if dados[:2] == b'\xff\xd8' else None
    flag = cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION
    if dim:
        m = max(dim)
        fr = 8 if m >= 1280 * 8 else 4 if m >= 1280 * 4 else 2 if m >= 1280 * 2 else 1
        flag = {1: flag, 2: cv2.IMREAD_REDUCED_COLOR_2 | cv2.IMREAD_IGNORE_ORIENTATION,
                4: cv2.IMREAD_REDUCED_COLOR_4 | cv2.IMREAD_IGNORE_ORIENTATION,
                8: cv2.IMREAD_REDUCED_COLOR_8 | cv2.IMREAD_IGNORE_ORIENTATION}[fr]
    img = cv2.imdecode(np.frombuffer(dados, np.uint8), flag)
    if img is None:
        raise ValueError('não consegui abrir a imagem')
    img = _gira(_reduz(img, 1280), ori)
    h, w = img.shape[:2]
    saida = []
    with PES['trava']:
        PES['det'].setInputSize((w, h))
        _, rostos = PES['det'].detect(img)
        for r in (rostos if rostos is not None else []):
            x, y, bw, bh = [float(v) for v in r[:4]]
            if bw < 36 or bh < 36 or float(r[14]) < 0.75:
                continue
            try:
                al = PES['rec'].alignCrop(img, r)
                ft = PES['rec'].feature(al).flatten().astype(np.float32)
            except Exception:  # noqa
                continue
            nrm = float(np.linalg.norm(ft)) or 1.0
            q = np.clip(np.round(ft / nrm * 127.0), -127, 127).astype(np.int8)
            lado = int(max(bw, bh) * 1.5)
            cx, cy = x + bw / 2, y + bh / 2
            x0, y0 = int(cx - lado / 2), int(cy - lado / 2)
            x1, y1 = x0 + lado, y0 + lado
            c = img[max(0, y0):min(h, y1), max(0, x0):min(w, x1)]
            if c.size == 0:
                continue
            ml, mt, mr, mb = max(0, -x0), max(0, -y0), max(0, x1 - w), max(0, y1 - h)
            if ml or mt or mr or mb:
                c = cv2.copyMakeBorder(c, mt, mb, ml, mr, cv2.BORDER_REPLICATE)
            c = cv2.resize(c, (72, 72), interpolation=cv2.INTER_AREA)
            saida.append({'x': round(x / w, 4), 'y': round(y / h, 4), 'w': round(bw / w, 4), 'h': round(bh / h, 4),
                          'e': base64.b64encode(q.tobytes()).decode('ascii'),
                          'c': base64.b64encode(cv2.imencode('.jpg', c, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes()).decode('ascii')})
    return {'rostos': saida}


def exportar_pessoa(dados):
    """Copia (não move) as fotos de uma pessoa para 'POR PESSOA/<nome>' dentro da pasta das fotos."""
    alvo = pasta_fotos(pasta_do_cliente(dados.get('origem') or dados.get('pasta')), dados.get('sub'))
    nome_p = re.sub(r'[\\/:*?"<>|]+', ' ', str(dados.get('pessoa') or 'Pessoa')).strip() or 'Pessoa'
    dest = alvo / 'POR PESSOA' / nome_p
    dest.mkdir(parents=True, exist_ok=True)
    copiadas, erros = 0, []
    for n in dados.get('nomes') or []:
        nome = nome_seguro(n)
        f = alvo / nome
        if not nome or not f.is_file():
            erros.append(str(n) + ' (não encontrado)')
            continue
        try:
            for x in alvo.iterdir():
                if x.is_file() and x.stem.lower() == f.stem.lower() and x.suffix.lower() in (EXT_FOTO | EXT_RAW | {'.xmp'}):
                    shutil.copy2(str(x), str(_livre(dest / x.name)))
            copiadas += 1
        except OSError as e:
            erros.append(nome + ' (' + str(e) + ')')
    return {'copiadas': copiadas, 'erros': erros, 'destino': str(dest)}


# ---------- Leitor de comprovantes (RapidOCR: instala sozinho antes de abrir o programa) ----------
OCR = {'ok': False, 'erro': '', 'motor': None, 'nome': '', 'trava': threading.Lock()}


def _ocr_carregar():
    try:
        import importlib
        importlib.invalidate_caches()
        try:
            from rapidocr_onnxruntime import RapidOCR as _R
            nome = 'rapidocr_onnxruntime'
        except Exception:  # noqa
            from rapidocr import RapidOCR as _R
            nome = 'rapidocr'
        OCR['motor'] = _R()
        OCR['nome'] = nome
        OCR['ok'] = True
        OCR['erro'] = ''
        return True
    except Exception as e:  # noqa
        OCR['erro'] = OCR['erro'] or ('não instalado (%s)' % str(e)[:120])
        return False


def ocr_garantir_instalado():
    """Se o RapidOCR não estiver instalado, instala AGORA (antes de abrir a janela). Só na primeira vez."""
    if _ocr_carregar():
        print(" Leitor de comprovantes: RapidOCR ativo.")
        return
    if ler_config().get('auto_instalar_ocr') is False or os.environ.get('GESTAO_SEM_INSTALAR') == '1':
        return
    print(" Instalando o leitor de comprovantes (RapidOCR). Só na primeira vez, precisa de internet; pode levar alguns minutos…")
    base = [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--quiet']
    planos = [
        # 1) sem trazer outro OpenCV (mantém o headless que o programa usa)
        [['--no-deps', 'rapidocr-onnxruntime'], ['onnxruntime', 'pyclipper', 'Shapely', 'PyYAML', 'six', 'Pillow', 'numpy', 'tqdm', 'opencv-python-headless']],
        # 2) instalação completa
        [['rapidocr-onnxruntime']],
    ]
    for plano in planos:
        try:
            ok = True
            for extra_user in ([], ['--user']):
                ok = True
                for pacotes in plano:
                    r = subprocess.run(base + extra_user + pacotes, capture_output=True, text=True, timeout=1800)
                    if r.returncode != 0:
                        OCR['erro'] = ((r.stderr or r.stdout or 'falha ao instalar')[-300:]).strip()
                        ok = False
                        break
                if ok:
                    break
            if ok and _ocr_carregar():
                print(" RapidOCR instalado e ativo.")
                return
        except Exception as e:  # noqa
            OCR['erro'] = str(e)
    print(" Não consegui instalar o RapidOCR (%s). Os comprovantes serão lidos pelo método antigo, dentro da página." % OCR['erro'][:160])


def ocr_texto(dados):
    """Lê uma imagem (bytes) e devolve o texto em linhas, na ordem de leitura."""
    if not OCR['ok']:
        raise ValueError('leitor de comprovantes indisponível: ' + (OCR['erro'] or 'RapidOCR não instalado'))
    img = None
    if CV['ok']:
        img = cv2.imdecode(np.frombuffer(dados, np.uint8), cv2.IMREAD_COLOR)
        if img is not None:
            h, w = img.shape[:2]
            m = max(h, w)
            alvo = 1800 if m < 1400 else (3000 if m > 3000 else 0)
            if alvo:
                f = alvo / m
                img = cv2.resize(img, (int(w * f), int(h * f)), interpolation=cv2.INTER_CUBIC if f > 1 else cv2.INTER_AREA)
    with OCR['trava']:
        res = OCR['motor'](img if img is not None else dados)
    itens = res[0] if isinstance(res, tuple) else res
    linhas = []
    for it in (itens or []):
        try:
            caixa, texto = it[0], str(it[1])
            ys = [float(pt[1]) for pt in caixa]
            xs = [float(pt[0]) for pt in caixa]
        except Exception:  # noqa
            continue
        linhas.append({'t': texto, 'y': sum(ys) / 4, 'x': min(xs), 'h': max(ys) - min(ys)})
    linhas.sort(key=lambda a: a['y'])
    grupos = []
    for a in linhas:
        if grupos and abs(a['y'] - grupos[-1]['y']) <= max(8.0, 0.6 * grupos[-1]['h']):
            grupos[-1]['it'].append(a)
            grupos[-1]['y'] = sum(i['y'] for i in grupos[-1]['it']) / len(grupos[-1]['it'])
        else:
            grupos.append({'y': a['y'], 'h': a['h'], 'it': [a]})
    return '\n'.join(' '.join(i['t'] for i in sorted(g['it'], key=lambda i: i['x'])) for g in grupos)


# ---------- IA local gratuita (Ollama + Qwen 2.5) para entender texto livre ----------
OLLAMA = 'http://127.0.0.1:11434'
IA = {'baixando': None, 'instalando': False, 'erro': '', 'msg': ''}
IA_MODELOS = ['qwen2.5:7b', 'qwen2.5:3b']


def _ollama(caminho, dados=None, timeout=10):
    req = urllib.request.Request(OLLAMA + caminho, data=(json.dumps(dados).encode('utf-8') if dados is not None else None),
                                 headers={'Content-Type': 'application/json'})
    return urllib.request.urlopen(req, timeout=timeout)


def _ollama_exe():
    achou = shutil.which('ollama')
    if achou:
        return achou
    for base in (os.environ.get('LOCALAPPDATA'), os.environ.get('ProgramFiles')):
        if base:
            c = Path(base) / 'Programs' / 'Ollama' / 'ollama.exe'
            if c.is_file():
                return str(c)
            c = Path(base) / 'Ollama' / 'ollama.exe'
            if c.is_file():
                return str(c)
    return ''


def _ollama_modelos():
    try:
        with _ollama('/api/tags', timeout=2) as r:
            return [m.get('name', '') for m in json.loads(r.read().decode('utf-8')).get('models', [])]
    except Exception:  # noqa
        return None


def ia_status():
    mods = _ollama_modelos()
    exe = _ollama_exe()
    escolhido = ''
    if mods:
        for pref in IA_MODELOS:
            if pref in mods:
                escolhido = pref
                break
        if not escolhido:
            for m in mods:
                if m.startswith(('qwen2.5', 'qwen3', 'llama3', 'gemma')):
                    escolhido = m
                    break
    return {'rodando': mods is not None, 'instalado': bool(exe) or mods is not None, 'modelos': mods or [], 'modelo': escolhido,
            'baixando': IA['baixando'], 'instalando': IA['instalando'], 'erro': IA['erro'], 'msg': IA['msg'],
            'windows': os.name == 'nt'}


def ia_ligar():
    """Se o Ollama está instalado mas parado, liga em segundo plano."""
    if _ollama_modelos() is not None:
        return True
    exe = _ollama_exe()
    if not exe:
        return False
    try:
        kw = {'creationflags': 0x08000000} if os.name == 'nt' else {}
        IA['proc'] = subprocess.Popen([exe, 'serve'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
    except Exception:  # noqa
        return False
    for _ in range(30):
        time.sleep(0.5)
        if _ollama_modelos() is not None:
            return True
    return False


def _ia_instalar_sync():
    IA['instalando'] = True
    IA['erro'] = ''
    IA['msg'] = 'Instalando o Ollama (pode levar alguns minutos)…'
    try:
        if os.name != 'nt':
            IA['erro'] = 'Instale o Ollama em https://ollama.com/download e depois clique em Verificar.'
            return
        r = subprocess.run(['winget', 'install', '-e', '--id', 'Ollama.Ollama', '--silent',
                            '--accept-package-agreements', '--accept-source-agreements'],
                           capture_output=True, text=True, timeout=1800)
        if r.returncode != 0 and not _ollama_exe():
            IA['erro'] = 'Não consegui instalar sozinho. Baixe o instalador em https://ollama.com/download, instale e clique em Verificar.'
        else:
            IA['msg'] = 'Ollama instalado.'
            try:   # o instalador abre a janelinha do Ollama: fecha, o programa liga o serviço escondido
                subprocess.run(['taskkill', '/F', '/IM', 'ollama app.exe'], capture_output=True, timeout=20, creationflags=0x08000000)
            except Exception:  # noqa
                pass
    except Exception as e:  # noqa
        IA['erro'] = 'Não consegui instalar sozinho (%s). Baixe em https://ollama.com/download e clique em Verificar.' % str(e)[:80]
    finally:
        IA['instalando'] = False


def ia_instalar():
    if IA['instalando']:
        return
    threading.Thread(target=_ia_instalar_sync, daemon=True).start()


def _ram_gb():
    try:
        if os.name == 'nt':
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [('l', ctypes.c_ulong), ('u', ctypes.c_ulong), ('total', ctypes.c_ulonglong), ('a', ctypes.c_ulonglong),
                            ('b', ctypes.c_ulonglong), ('c', ctypes.c_ulonglong), ('d', ctypes.c_ulonglong), ('e', ctypes.c_ulonglong), ('f', ctypes.c_ulonglong)]
            m = MS()
            m.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.total / 2 ** 30
        return os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') / 2 ** 30
    except Exception:  # noqa
        return 16.0


def ia_garantir_instalado():
    """No início: confere se o Ollama existe; se não, instala ANTES de abrir a janela. O modelo baixa em segundo plano."""
    if ler_config().get('auto_instalar_ia') is False or os.environ.get('GESTAO_SEM_INSTALAR') == '1':
        return
    if not _ollama_exe() and _ollama_modelos() is None:
        print(" IA local (Ollama) não encontrada: instalando agora. Só na primeira vez, precisa de internet; pode levar alguns minutos…")
        _ia_instalar_sync()
        if IA['erro']:
            print(" ", IA['erro'])
            return
        print(" Ollama instalado.")
    else:
        print(" IA local (Ollama) encontrada.")

    def depois():
        if not ia_ligar():
            return
        if not ia_status()['modelo']:
            modelo = 'qwen2.5:7b' if _ram_gb() >= 12 else 'qwen2.5:3b'
            print(" Baixando o modelo de IA %s em segundo plano (uns 2 a 5 GB; o programa já pode ser usado)…" % modelo)
            ia_baixar(modelo)
    threading.Thread(target=depois, daemon=True).start()


def ia_baixar(modelo):
    modelo = modelo if modelo in IA_MODELOS else IA_MODELOS[0]
    if IA['baixando']:
        return
    if not ia_ligar():
        IA['erro'] = 'O Ollama não está ligado. Instale-o primeiro.'
        return
    IA['erro'] = ''
    IA['baixando'] = {'modelo': modelo, 'pct': 0, 'status': 'começando…'}

    def corre():
        try:
            with _ollama('/api/pull', {'name': modelo, 'stream': True}, timeout=3600) as r:
                for linha in r:
                    try:
                        j = json.loads(linha.decode('utf-8'))
                    except Exception:  # noqa
                        continue
                    if j.get('error'):
                        IA['erro'] = str(j['error'])[:200]
                        return
                    t, c = j.get('total'), j.get('completed')
                    IA['baixando'] = {'modelo': modelo, 'pct': round(100.0 * c / t, 1) if t and c is not None else IA['baixando']['pct'], 'status': j.get('status', '')}
        except Exception as e:  # noqa
            IA['erro'] = 'Falha ao baixar o modelo: ' + str(e)[:150]
        finally:
            IA['baixando'] = None
    threading.Thread(target=corre, daemon=True).start()


IA_CAMPOS = {
    'casal': 'nomes do casal', 'nome_noiva': 'noiva', 'nome_noivo': 'noivo',
    'data': 'data do casamento AAAA-MM-DD', 'hora_cerimonia': 'hora da cerimônia HH:MM',
    'tel_noiva': 'telefone da noiva', 'tel_noivo': 'telefone do noivo', 'insta_noiva': 'instagram da noiva', 'insta_noivo': 'instagram do noivo',
    'cerimonialista': 'cerimonialista', 'padrinhos': 'qtde padrinhos', 'convidados': 'qtde convidados',
    'local_cerimonia': 'local da cerimônia', 'endereco_cerimonia': 'endereço da cerimônia',
    'local_recepcao': 'local da recepção', 'endereco_recepcao': 'endereço da recepção',
    'pacote': 'pacote contratado', 'total': 'valor total (número)', 'entrada_valor': 'entrada (número)',
    'entrada_data': 'data da entrada AAAA-MM-DD', 'num_parcelas': 'qtde parcelas', 'valor_parcela': 'valor da parcela (número)',
    'primeira_parcela': 'mês da 1ª parcela AAAA-MM', 'data_prewedding': 'data do pré-wedding AAAA-MM-DD', 'local_prewedding': 'local do pré-wedding'}
IA_NUMEROS = {'padrinhos', 'convidados', 'total', 'entrada_valor', 'num_parcelas', 'valor_parcela'}


def ia_extrair(texto, preferido=''):
    st = ia_status()
    if not st['rodando'] and not ia_ligar():
        raise ValueError('A IA local (Ollama) não está instalada ou ligada.')
    st = ia_status()
    if not st['modelo']:
        raise ValueError('Falta baixar o modelo de IA (qwen2.5).')
    esquema = {'type': 'object', 'properties': {k: ({'type': 'number'} if k in IA_NUMEROS else {'type': 'string'}) for k in IA_CAMPOS},
               'required': []}
    hoje = datetime.date.today().isoformat()
    sistema = ('Extraia dados de um texto de casamento (pt-BR). Hoje é %s. Responda só JSON. Omita o que não estiver no texto; nunca invente. '
               'Datas AAAA-MM-DD (sem ano: próxima ocorrência). Valores em reais como número. Campos: ' % hoje) + '; '.join('%s=%s' % (k, v) for k, v in IA_CAMPOS.items())
    exemplo = {'casal': 'Ana e Bruno', 'data': '2027-12-12', 'hora_cerimonia': '17:00', 'convidados': 120}
    sistema2 = sistema + ' Exemplo do formato da resposta (use só os campos que o texto realmente informa): ' + json.dumps(exemplo, ensure_ascii=False)
    inicio = time.time()
    mods = st['modelos']
    primeiro = preferido if preferido in mods else st['modelo']
    candidatos = [primeiro] + [m for m in IA_MODELOS if m in mods and m != primeiro]
    limpo, bruto, ultimo_erro = {}, '', ''
    for modelo in candidatos:
        for fmt, sis, cpu in ((esquema, sistema, False), ('json', sistema2, False), ('json', sistema2, True)):
            opts = {'temperature': 0, 'num_ctx': 3072, 'num_predict': 450}
            if cpu:
                opts['num_gpu'] = 0          # força só o processador (placas de vídeo antigas costumam falhar)
            dados = {'model': modelo, 'stream': False, 'format': fmt, 'options': opts, 'keep_alive': '10m',
                     'messages': [{'role': 'system', 'content': sis}, {'role': 'user', 'content': texto[:6000]}]}
            try:
                with _ollama('/api/chat', dados, timeout=900) as r:
                    corpo = json.loads(r.read().decode('utf-8'))
            except urllib.error.HTTPError as e:
                try:
                    ultimo_erro = json.loads(e.read().decode('utf-8')).get('error', '') or str(e)
                except Exception:  # noqa
                    ultimo_erro = str(e)
                if 'memory' in ultimo_erro.lower():
                    break                      # falta memória: tenta o próximo modelo (menor)
                continue                       # outro erro: tenta de novo em modo mais simples/processador
            bruto = (corpo.get('message') or {}).get('content') or ''
            try:
                obj = json.loads(bruto)
            except ValueError:
                obj = {}
            if not isinstance(obj, dict):
                obj = {}
            limpo = {}
            for k in IA_CAMPOS:
                v = obj.get(k)
                if v is None or v == '' or v == 0 or v == 'null':
                    continue
                limpo[k] = v
            if limpo:
                return {'campos': limpo, 'modelo': modelo, 'bruto': bruto[:600], 'seg': round(time.time() - inicio, 1)}
            ultimo_erro = ''
        else:
            if not ultimo_erro:
                return {'campos': {}, 'modelo': modelo, 'bruto': bruto[:600], 'seg': round(time.time() - inicio, 1)}
    if ultimo_erro:
        dica = ''
        if 'memory' in ultimo_erro.lower():
            dica = ' Falta memória para este modelo: baixe a versão leve (3B) em Configurações > IA e motores.'
        raise ValueError('O Ollama respondeu com erro: ' + ultimo_erro[:220] + dica)
    return {'campos': limpo, 'modelo': candidatos[-1], 'bruto': bruto[:600], 'seg': round(time.time() - inicio, 1)}


def cv_analisa(f, miniatura=False, rosto=False, so_mini=False, gpu=True):
    """Lê a foto (JPG ou prévia do RAW) já reduzida, mede qualidade e devolve tudo em um dicionário."""
    dados = previa_jpeg(f)
    if not dados:
        raise ValueError('sem prévia dentro do arquivo')
    ori = exif_basico(f)[0]
    dim = _jpeg_dim(dados) if dados[:2] == b'\xff\xd8' else None
    flag = cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION
    if dim:
        m = max(dim)
        fr = 8 if m >= 640 * 8 else 4 if m >= 640 * 4 else 2 if m >= 640 * 2 else 1
        flag = {1: flag, 2: cv2.IMREAD_REDUCED_COLOR_2 | cv2.IMREAD_IGNORE_ORIENTATION,
                4: cv2.IMREAD_REDUCED_COLOR_4 | cv2.IMREAD_IGNORE_ORIENTATION,
                8: cv2.IMREAD_REDUCED_COLOR_8 | cv2.IMREAD_IGNORE_ORIENTATION}[fr]
    img = cv2.imdecode(np.frombuffer(dados, np.uint8), flag)
    if img is None:
        raise ValueError('não consegui abrir a imagem')
    img = _gira(_reduz(img, 640), ori)
    out = {}
    if miniatura or so_mini:
        t = _reduz(img, 360)
        out['thumb'] = base64.b64encode(cv2.imencode('.jpg', t, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()).decode('ascii')
    if rosto:
        out['img'] = base64.b64encode(cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()).decode('ascii')
    if so_mini:
        return out
    ocl = bool(gpu and CV['usa_opencl'])
    try:
        g = cv2.cvtColor(cv2.UMat(img) if ocl else img, cv2.COLOR_BGR2GRAY)
        lap = cv2.Laplacian(g, cv2.CV_32F, ksize=1)
        if ocl:
            g, lap = g.get(), lap.get()
    except Exception:
        ocl = False
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        lap = cv2.Laplacian(g, cv2.CV_32F, ksize=1)
    h, w = g.shape
    v, lum, dk, br = [], 0.0, 0.0, 0.0
    for ty in range(8):
        for tx in range(8):
            x0, x1 = max(1, tx * w // 8), min(w - 1, (tx + 1) * w // 8)
            y0, y1 = max(1, ty * h // 8), min(h - 1, (ty + 1) * h // 8)
            l = lap[y0:y1, x0:x1]
            c = g[y0:y1, x0:x1]
            if l.size == 0:
                v.append(0.0)
                continue
            m1 = float(l.mean())
            v.append(max(0.0, float((l * l).mean()) - m1 * m1))
            lum += float(c.mean())
            dk += float((c < 25).mean())
            br += float((c > 235).mean())
    sv = sorted(v, reverse=True)
    pq = cv2.resize(g, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    d = cv2.dct(pq)[:8, :8].flatten()
    med = float(np.median(d[1:]))
    out.update({
        'S': round(sum(sv[:8]) / 8, 1), 'noise': round(sum(sv[-16:]) / 16, 1), 'luma': round(lum / 64),
        'dark': round(dk / 64, 3), 'bright': round(br / 64, 3),
        'hash': ''.join('1' if (i and float(x) > med) else '0' for i, x in enumerate(d)),
        'via': 'opencl' if ocl else 'cpu'})
    return out


def _ps_dialogo(tipo, inicial='', titulo='', filtro=''):
    """Janela de escolher pasta/arquivos do Windows via PowerShell (usada quando o Python não tem o tkinter,
    como no Python embutido do instalador). Devolve a lista de caminhos escolhidos."""
    q = lambda t: str(t).replace("'", "''")
    ini = inicial if inicial and os.path.isdir(inicial) else ''
    if tipo == 'pasta':
        corpo = ("$d=New-Object System.Windows.Forms.FolderBrowserDialog;$d.Description='%s';%s"
                 "$f=New-Object System.Windows.Forms.Form;$f.TopMost=$true;"
                 "if($d.ShowDialog($f) -eq 'OK'){Write-Output $d.SelectedPath}") % (q(titulo), ("$d.SelectedPath='%s';" % q(ini)) if ini else '')
    else:
        corpo = ("$d=New-Object System.Windows.Forms.OpenFileDialog;$d.Multiselect=$true;$d.Title='%s';$d.Filter='%s';%s"
                 "$f=New-Object System.Windows.Forms.Form;$f.TopMost=$true;"
                 "if($d.ShowDialog($f) -eq 'OK'){$d.FileNames|ForEach-Object{Write-Output $_}}") % (q(titulo), q(filtro), ("$d.InitialDirectory='%s';" % q(ini)) if ini else '')
    cmd = ['powershell', '-NoProfile', '-STA', '-Command',
           "Add-Type -AssemblyName System.Windows.Forms;[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + corpo]
    r = subprocess.run(cmd, capture_output=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError('O seletor não está disponível neste computador. Digite o caminho no campo.')
    return [x.strip() for x in r.stdout.decode('utf-8', 'replace').splitlines() if x.strip()]


def escolher_pasta(inicial=''):
    codigo = (
        "import tkinter as tk\nfrom tkinter import filedialog\n"
        "r=tk.Tk();r.withdraw()\n"
        "try:\n r.attributes('-topmost',True)\nexcept Exception:\n pass\n"
        "print(filedialog.askdirectory(initialdir=%r,title='Escolha a pasta do cliente') or '')\n" % (inicial if inicial and os.path.isdir(inicial) else '')
    )
    r = subprocess.run([sys.executable, '-c', codigo], capture_output=True, text=True, timeout=600)
    if r.returncode != 0 and os.name == 'nt':
        l = _ps_dialogo('pasta', inicial, 'Escolha a pasta')
        return os.path.normpath(l[0]) if l else ''
    if r.returncode != 0:
        raise RuntimeError('O seletor de pasta não está disponível neste computador. Digite o caminho no campo.')
    out = (r.stdout or '').strip()
    return os.path.normpath(out) if out else ''


def escolher_fotos(inicial=''):
    """Abre a janela do Windows para escolher uma ou mais fotos (sem copiar nada). Devolve a pasta e os nomes."""
    codigo = (
        "import tkinter as tk, json\nfrom tkinter import filedialog\n"
        "r=tk.Tk();r.withdraw()\n"
        "try:\n r.attributes('-topmost',True)\nexcept Exception:\n pass\n"
        "fs=filedialog.askopenfilenames(initialdir=%r,title='Escolha as fotos',filetypes=[('Fotos','*.jpg *.jpeg *.png *.webp *.cr2 *.cr3 *.nef *.arw *.dng *.raf *.orf *.rw2'),('Todos os arquivos','*.*')])\n"
        "print(json.dumps(list(fs)))\n" % (inicial if inicial and os.path.isdir(inicial) else '')
    )
    r = subprocess.run([sys.executable, '-c', codigo], capture_output=True, text=True, timeout=600)
    if r.returncode != 0 and os.name == 'nt':
        lista = _ps_dialogo('arquivos', inicial, 'Escolha as fotos',
                            'Fotos|*.jpg;*.jpeg;*.png;*.webp;*.cr2;*.cr3;*.nef;*.arw;*.dng;*.raf;*.orf;*.rw2|Todos os arquivos|*.*')
    elif r.returncode != 0:
        raise RuntimeError('O seletor de fotos não está disponível neste computador. Use "Escolher a pasta".')
    else:
        linhas = [x for x in (r.stdout or '').strip().splitlines() if x.strip()]
        lista = json.loads(linhas[-1]) if linhas else []
    if not lista:
        return {'pasta': '', 'nomes': []}
    pastas = collections.Counter(os.path.dirname(x) for x in lista)
    pasta = pastas.most_common(1)[0][0]
    nomes = [os.path.basename(x) for x in lista if os.path.dirname(x) == pasta and Path(x).suffix.lower() in (EXT_FOTO | EXT_RAW)]
    return {'pasta': os.path.normpath(pasta), 'nomes': nomes}


# ---------- vídeo (FFmpeg) ----------
EXT_VID = {'.mp4', '.mov', '.m4v', '.mkv', '.avi', '.webm', '.mts', '.m2ts', '.mpg', '.mpeg', '.3gp', '.wmv', '.mxf'}
EXT_AUD = {'.mp3', '.m4a', '.aac', '.wav', '.ogg', '.flac', '.wma', '.opus'}
EXT_FOTO_VD = {'.jpg', '.jpeg', '.png', '.webp'}
VD = {'exe': '', 'versao': '', 'instalando': False, 'erro': ''}
VD_JOBS = {}
VD_TOK = collections.OrderedDict()
_SEM_JANELA = {'creationflags': 0x08000000} if sys.platform.startswith('win') else {}


def _vd_testa(exe):
    try:
        r = subprocess.run([str(exe), '-version'], capture_output=True, text=True, timeout=20, **_SEM_JANELA)
        if r.returncode == 0 and 'ffmpeg' in (r.stdout or '').lower():
            return (r.stdout.splitlines() or [''])[0][:80]
    except Exception:  # noqa
        pass
    return ''


def vd_ffmpeg(recarregar=False):
    """Procura o FFmpeg: configuração, pasta do programa, PATH, imageio-ffmpeg e pastas comuns do Windows."""
    if VD['exe'] and not recarregar and Path(VD['exe']).exists():
        return VD['exe']
    cand = []
    c = ler_config().get('ffmpeg')
    if c:
        cand.append(c)
    cand += [str(DADOS / 'ffmpeg' / 'ffmpeg.exe'), str(DADOS / 'ffmpeg' / 'ffmpeg'), str(BASE / 'ffmpeg' / 'ffmpeg.exe'), str(BASE / 'ffmpeg.exe')]
    w = shutil.which('ffmpeg')
    if w:
        cand.append(w)
    try:
        import imageio_ffmpeg  # noqa
        cand.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:  # noqa
        pass
    for raiz in (r'C:\ffmpeg\bin', r'C:\Program Files\ffmpeg\bin', r'C:\Program Files (x86)\ffmpeg\bin',
                 os.path.expandvars(r'%LOCALAPPDATA%\Microsoft\WinGet\Links'), os.path.expandvars(r'%USERPROFILE%\scoop\shims'),
                 '/usr/bin', '/usr/local/bin', '/opt/homebrew/bin'):
        cand.append(os.path.join(raiz, 'ffmpeg.exe' if sys.platform.startswith('win') else 'ffmpeg'))
    for x in cand:
        if x and os.path.isfile(x):
            v = _vd_testa(x)
            if v:
                VD['exe'], VD['versao'], VD['erro'] = x, v, ''
                return x
    VD['exe'] = ''
    return ''


def vd_motor():
    exe = vd_ffmpeg()
    return {'ok': bool(exe), 'exe': exe, 'versao': VD['versao'], 'instalando': VD['instalando'], 'erro': VD['erro']}


def vd_instalar():
    if vd_ffmpeg() or VD['instalando']:
        return vd_motor()
    VD['instalando'], VD['erro'] = True, ''

    def corre():
        try:
            for extra in ([], ['--user']):
                r = subprocess.run([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--quiet'] + extra + ['imageio-ffmpeg'],
                                   capture_output=True, text=True, timeout=1800, **_SEM_JANELA)
                if r.returncode == 0:
                    import importlib
                    importlib.invalidate_caches()
                    if vd_ffmpeg(True):
                        return
                    VD['erro'] = 'Instalado, mas é preciso fechar e abrir o programa de novo.'
                    return
                VD['erro'] = ((r.stderr or r.stdout or 'falha ao instalar')[-300:]).strip()
        except Exception as e:  # noqa
            VD['erro'] = str(e)
        finally:
            VD['instalando'] = False
    threading.Thread(target=corre, daemon=True).start()
    return vd_motor()


def _vd_arq(pasta, nome):
    f = pasta_do_cliente(pasta) / nome_seguro(nome)
    if not f.is_file():
        raise ValueError('Arquivo não encontrado: ' + str(nome))
    return f


def vd_tipo(f):
    e = Path(f).suffix.lower()
    return 'video' if e in EXT_VID else 'audio' if e in EXT_AUD else 'foto' if (e in EXT_FOTO_VD or e in EXT_RAW) else ''


def vd_listar(pasta):
    base = pasta_do_cliente(pasta)
    if not base.is_dir():
        raise ValueError('A pasta não existe.')
    out = []
    for f in sorted(base.iterdir(), key=lambda x: x.name.lower()):
        if f.is_file() and not f.name.startswith('.'):
            t = vd_tipo(f)
            if t:
                try:
                    st = f.stat()
                    out.append({'nome': f.name, 'tipo': t, 'tam': st.st_size, 'mtime': int(st.st_mtime)})
                except OSError:
                    pass
    return out


def vd_info(f):
    exe = vd_ffmpeg()
    if not exe:
        raise ValueError('O FFmpeg ainda não está instalado.')
    r = subprocess.run([exe, '-hide_banner', '-i', str(f)], capture_output=True, text=True, timeout=60, errors='replace', **_SEM_JANELA)
    t = r.stderr or ''
    d = {'tipo': vd_tipo(f), 'dur': 0.0, 'w': 0, 'h': 0, 'fps': 0.0, 'audio': False}
    m = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', t)
    if m:
        d['dur'] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    d['audio'] = bool(re.search(r'Stream #\d+:\d+.*Audio:', t))
    mv = re.search(r'Stream #\d+:\d+[^\n]*Video:[^\n]*', t)
    if mv and 'attached pic' not in mv.group(0):
        linha = mv.group(0)
        mm = re.search(r'[ ,](\d{2,5})x(\d{2,5})', linha)
        if mm:
            d['w'], d['h'] = int(mm.group(1)), int(mm.group(2))
        mf = re.search(r'(\d+(?:\.\d+)?)\s*fps', linha)
        if mf:
            d['fps'] = float(mf.group(1))
        rot = re.search(r'(?:rotate\s*:\s*|rotation of\s*)(-?\d+)', t)
        if rot and abs(int(float(rot.group(1)))) % 180 == 90:
            d['w'], d['h'] = d['h'], d['w']
    return d


def vd_thumb(f, t, w):
    exe = vd_ffmpeg()
    if not exe:
        raise ValueError('O FFmpeg ainda não está instalado.')
    w = int(max(48, min(1280, w)))
    r = subprocess.run([exe, '-v', 'error', '-ss', '%.3f' % max(0.0, t), '-i', str(f), '-frames:v', '1', '-vf', 'scale=%d:-2' % w,
                        '-f', 'image2pipe', '-vcodec', 'mjpeg', '-q:v', '4', 'pipe:1'], capture_output=True, timeout=60, **_SEM_JANELA)
    if r.returncode != 0 or not r.stdout:
        raise ValueError('Não consegui ler um quadro do vídeo.')
    return r.stdout


def vd_token(f):
    tk = uuid.uuid4().hex
    VD_TOK[tk] = str(f)
    while len(VD_TOK) > 400:
        VD_TOK.popitem(last=False)
    return '/api/vd-arq/%s/%s' % (tk, urllib.request.quote(Path(f).name))


# ---------- sobreposições (efeitos por cima do vídeo) ----------
VD_FX_IDS = ['leak_quente', 'leak_rosa', 'leak_azul', 'brilhos', 'bokeh_dourado', 'bokeh_rosa', 'poeira', 'neve', 'chuva', 'grao16', 'piscar', 'vhs', 'sonho']
_HASH = "255*gt(st(0,sin(X*12.9898+Y*78.233)*43758.5453)-floor(ld(0)),%s)"


def _vd_fx(fid, W, H, fps, op):
    """Devolve (fonte_lavfi | None, tipo, dados). tipo: 'tela' (mistura 'screen' com a fonte), 'cadeia' (filtros no próprio clipe), 'grafo' (modelo com {V} e {O})."""
    w2, h2 = max(32, W // 2 // 2 * 2), max(32, H // 2 // 2 * 2)
    w4, h4 = max(32, W // 4 // 2 * 2), max(32, H // 4 // 2 * 2)
    fim = ',scale=%d:%d:flags=bicubic,format=gbrp' % (W, H)
    cor = lambda r, g, b_: ',format=rgb24,colorchannelmixer=rr=%s:gg=%s:bb=%s,lutrgb=r=\'min(255,val*2.4)\':g=\'min(255,val*2.4)\':b=\'min(255,val*2.4)\'' % (r, g, b_)
    if fid.startswith('leak_'):
        c1, c2 = {'leak_quente': ('0xff8a1f', '0xff2d55'), 'leak_rosa': ('0xff5fa8', '0xffb36b'), 'leak_azul': ('0x2f6bff', '0x19e0ff')}[fid]
        return ('gradients=s=%dx%d:r=%d:c0=0x000000:c1=%s:c2=%s:c3=0x000000:nb_colors=4:x0=0:y0=0:x1=%d:y1=%d:speed=0.02:type=linear,gblur=sigma=6' % (w4, h4, fps, c1, c2, w4, h4) + fim, 'tela', None)
    if fid == 'brilhos':
        return ("color=c=black:s=%dx%d:r=%d,format=gray,geq=lum='255*gt(random(1),0.9975)',gblur=sigma=0.7%s" % (w4, h4, fps, cor(1, 0.82, 0.4)) + fim, 'tela', None)
    if fid in ('bokeh_dourado', 'bokeh_rosa'):
        rgb = (1, 0.8, 0.45) if fid == 'bokeh_dourado' else (1, 0.55, 0.75)
        tw, th = max(8, W // 20), max(8, H // 20)
        return ("color=c=black:s=%dx%d:r=2,format=gray,geq=lum='255*gt(random(1),0.986)',scale=%d:%d:flags=bicubic,gblur=sigma=%d,fps=%d,tmix=frames=14%s"
                % (tw, th, w4, h4, max(3, w4 // 30), fps, cor(*rgb)) + fim, 'tela', None)
    if fid == 'poeira':
        return ("color=c=black:s=%dx%d:r=%d,format=gray,geq=lum='%s',scroll=vertical=0.0015:horizontal=0.0007,gblur=sigma=0.6%s" % (w2, h2, fps, _HASH % '0.9985', cor(0.9, 0.9, 0.8)) + fim, 'tela', None)
    if fid == 'neve':
        return ("color=c=black:s=%dx%d:r=%d,format=gray,geq=lum='%s',scroll=vertical=-0.012:horizontal=0.002,gblur=sigma=1.1%s" % (w2, h2, fps, _HASH % '0.994', cor(1, 1, 1)) + fim, 'tela', None)
    if fid == 'chuva':
        return ("color=c=black:s=%dx%d:r=%d,format=gray,geq=lum='%s',gblur=sigma=0.5:sigmaV=7,scroll=vertical=-0.08:horizontal=0.004%s" % (w2, h2, fps, _HASH % '0.985', cor(0.8, 0.88, 1)) + fim, 'tela', None)
    if fid == 'grao16':
        return (None, 'cadeia', ['noise=alls=%d:allf=t+u' % int(8 + 55 * op)])
    if fid == 'piscar':
        return (None, 'cadeia', ["eq=brightness='%.3f*sin(2*PI*t*6)':eval=frame" % (0.02 + 0.10 * op)])
    if fid == 'vhs':
        return (None, 'cadeia', ['rgbashift=rh=%d:bh=%d' % (-int(2 + 5 * op), int(2 + 5 * op)), 'noise=alls=%d:allf=t' % int(6 + 22 * op), 'unsharp=3:3:-0.4'])
    if fid == 'sonho':
        return (None, 'grafo', '[{V}]split[sa{n}][sb{n}];[sb{n}]gblur=sigma=%d,eq=brightness=0.04[sg{n}];[sa{n}][sg{n}]blend=all_mode=screen:all_opacity=%.2f[{O}]' % (max(8, W // 60), op))
    return None


# ---------- trilhas sonoras de modelo (sintetizadas, sem direitos autorais) ----------
VD_MUSICAS = {
    'm_romantica': dict(nome='Romântica', bpm=66, prog=[[62, 66, 69], [59, 62, 66], [55, 59, 62], [57, 61, 64]], estilo='piano', pad=0.5, bass=0.0, batida=False),
    'm_suave': dict(nome='Suave acústica', bpm=92, prog=[[55, 59, 62], [50, 54, 57], [52, 55, 59], [48, 52, 55]], estilo='violao', pad=0.25, bass=0.5, batida=False),
    'm_alegre': dict(nome='Alegre', bpm=118, prog=[[60, 64, 67], [55, 59, 62], [57, 60, 64], [53, 57, 60]], estilo='pluck', pad=0.15, bass=0.7, batida=True),
    'm_festa': dict(nome='Festa', bpm=124, prog=[[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]], estilo='stab', pad=0.15, bass=0.9, batida=True),
    'm_cinema': dict(nome='Cinematográfica', bpm=74, prog=[[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]], estilo='pad', pad=0.8, bass=0.6, batida=False),
}


def _sint(spec, dur_min=60.0, sr=44100):
    import numpy as np
    bpm = spec['bpm']
    beat = 60.0 / bpm
    barra = beat * 4
    barras = int(math.ceil(dur_min / barra / 4.0) * 4)
    n = int(barras * barra * sr)
    L = np.zeros(n, dtype=np.float64)
    R = np.zeros(n, dtype=np.float64)
    rng = np.random.RandomState(7)

    def freq(m):
        return 440.0 * 2 ** ((m - 69) / 12.0)

    def nota(m, dur, harm, atk, dec, vol, pan=0.5):
        f = freq(m)
        tt = np.arange(int(dur * sr)) / sr
        s = np.zeros_like(tt)
        for k_, a in enumerate(harm, 1):
            s += a * np.sin(2 * np.pi * f * k_ * tt + k_)
        env = np.minimum(1.0, tt / max(atk, 1e-3)) * np.exp(-tt * dec)
        rel = int(0.04 * sr)
        if len(env) > rel:
            env[-rel:] *= np.linspace(1, 0, rel)
        return s * env * vol * 0.2

    def poe(buf_l, buf_r, ini, sig, pan=0.5):
        i0 = int(ini * sr)
        if i0 >= n:
            return
        i1 = min(n, i0 + len(sig))
        sig = sig[:i1 - i0]
        buf_l[i0:i1] += sig * (1 - pan) * 1.4
        buf_r[i0:i1] += sig * pan * 1.4

    est = spec['estilo']
    for bi in range(barras):
        acorde = spec['prog'][bi % len(spec['prog'])]
        t0 = bi * barra
        if spec['pad'] > 0:
            for m in acorde:
                sg = nota(m - 12, barra * 1.02, [1, .35, .15], 0.35 if est != 'stab' else 0.05, 0.12 if est != 'pad' else 0.03, spec['pad'] * 1.2)
                poe(L, R, t0, sg, 0.35)
                poe(L, R, t0, nota(m, barra * 1.02, [1, .2], 0.5, 0.05, spec['pad'] * .7), 0.65)
        if spec['bass'] > 0:
            raiz = acorde[0] - 24
            passos = 4 if not spec['batida'] else 8
            for q in range(passos):
                tq = t0 + q * barra / passos
                poe(L, R, tq, nota(raiz, barra / passos * 0.95, [1, .3], 0.01, 3.0, spec['bass'] * 1.6), 0.5)
        if est in ('piano', 'violao', 'pluck'):
            passos = 8 if est != 'pluck' else 8
            seq = [0, 1, 2, 1, 2, 1, 0, 1] if est != 'pluck' else [0, 2, 1, 2, 0, 2, 1, 2]
            for q in range(passos):
                m = acorde[seq[q] % 3] + (12 if est != 'violao' else 0) + (12 if q % 4 == 3 else 0)
                harm = [1, .5, .25, .12] if est == 'piano' else [1, .6, .3, .2, .1]
                dec = 2.2 if est == 'piano' else 5.0
                poe(L, R, t0 + q * barra / passos, nota(m, 1.4, harm, 0.004, dec, 1.0), 0.3 + 0.4 * ((q * 3) % 5) / 4.0)
        if est == 'stab':
            for q in (0.0, 0.75, 1.5, 2.5, 3.0):
                for m in acorde:
                    poe(L, R, t0 + q * beat, nota(m + 12, beat * .5, [1, .6, .4, .3], 0.004, 7.0, 0.9), 0.5)
        if est == 'pad':
            if bi % 2 == 0:
                for q, k_ in enumerate((0, 1, 2, 1)):
                    poe(L, R, t0 + q * beat * 2, nota(acorde[k_ % 3] + 24, 2.6, [1, .3], 0.02, 1.8, 0.7), 0.7 - 0.4 * (q % 2))
        if spec['batida']:
            for q in range(4):
                tq = t0 + q * beat
                kt = np.arange(int(0.22 * sr)) / sr
                kick = np.sin(2 * np.pi * (45 * kt + 90 * (1 - np.exp(-kt * 28)) / 28 * 1.0)) * np.exp(-kt * 14) * 0.9
                poe(L, R, tq, kick * 0.9, 0.5)
                ht = np.arange(int(0.06 * sr)) / sr
                nz = rng.randn(len(ht))
                nz = np.diff(np.concatenate([[0], nz]))
                poe(L, R, tq + beat * 0.5, nz * np.exp(-ht * 70) * 0.18, 0.62)
                if q in (1, 3):
                    ct = np.arange(int(0.12 * sr)) / sr
                    poe(L, R, tq, rng.randn(len(ct)) * np.exp(-ct * 28) * 0.22, 0.45)
    # reverb simples (ecos)
    for atraso, g in ((0.11, 0.28), (0.23, 0.18), (0.37, 0.11)):
        d = int(atraso * sr)
        L[d:] += R[:-d] * g
        R[d:] += L[:-d] * g
    m = max(1e-6, float(max(abs(L).max(), abs(R).max())))
    L, R = L / m * 0.8, R / m * 0.8
    f = int(0.03 * sr)
    for a in (L, R):
        a[:f] *= np.linspace(0, 1, f)
        a[-f:] *= np.linspace(1, 0, f)
    return np.stack([L, R], axis=1), sr


def vd_musica_modelo(mid, destino):
    if mid not in VD_MUSICAS:
        raise ValueError('Trilha desconhecida.')
    dest = pasta_do_cliente(destino)
    if not dest.is_dir():
        raise ValueError('A pasta da cliente não existe.')
    spec = VD_MUSICAS[mid]
    exe = vd_ffmpeg()
    if not exe:
        raise ValueError('O FFmpeg ainda não está instalado.')
    alvo = dest / ('Trilha - %s.mp3' % spec['nome'])
    if not alvo.is_file():
        import numpy as np
        dados, sr = _sint(spec)
        pcm = (np.clip(dados, -1, 1) * 32767).astype('<i2').tobytes()
        r = subprocess.run([exe, '-v', 'error', '-f', 's16le', '-ar', str(sr), '-ac', '2', '-i', 'pipe:0', '-c:a', 'libmp3lame', '-b:a', '160k', '-y', str(alvo)],
                           input=pcm, capture_output=True, timeout=300, **_SEM_JANELA)
        if r.returncode != 0:
            raise ValueError('Não consegui criar a trilha: ' + (r.stderr or b'').decode('utf-8', 'replace')[-200:])
    n = int(alvo.stat().st_size)
    return {'pasta': str(dest), 'nome': alvo.name, 'dur': round(vd_info(alvo)['dur'], 2), 'bytes': n}


def vd_copiar(d):
    """Copia um arquivo escolhido para a pasta da cliente (se já não estiver dentro dela)."""
    f = _vd_arq(d.get('pasta'), d.get('nome'))
    dest = pasta_do_cliente(d.get('destino'))
    if not dest.is_dir():
        raise ValueError('A pasta da cliente não existe.')
    try:
        fr, dr = f.resolve(), dest.resolve()
        if dr == fr.parent or dr in fr.parents:
            return {'pasta': str(f.parent), 'nome': f.name, 'copiado': False}
    except OSError:
        pass
    alvo = dest / f.name
    n = 2
    while alvo.exists():
        try:
            if alvo.stat().st_size == f.stat().st_size:
                return {'pasta': str(dest), 'nome': alvo.name, 'copiado': False}
        except OSError:
            pass
        alvo = dest / ('%s (%d)%s' % (f.stem, n, f.suffix))
        n += 1
    shutil.copy2(str(f), str(alvo))
    return {'pasta': str(dest), 'nome': alvo.name, 'copiado': True}


def _vd_aext(o):
    """Filtros de melhoria de áudio (voz, ruído, graves/agudos, normalizar) para trilhas e camadas."""
    ext = []
    if o.get('voz'):
        ext.append('highpass=f=90')
    if o.get('ruido'):
        v = o.get('ruido')
        ext.append('afftdn=nr=%d:nf=-35' % max(6, min(40, int(v if not isinstance(v, bool) else 15))))
    try:
        gr_, ag_ = float(o.get('graves') or 0), float(o.get('agudos') or 0)
    except (TypeError, ValueError):
        gr_, ag_ = 0.0, 0.0
    if gr_:
        ext.append('bass=g=%.1f' % max(-15.0, min(15.0, gr_)))
    if ag_:
        ext.append('treble=g=%.1f' % max(-15.0, min(15.0, ag_)))
    if o.get('norm'):
        ext.append('loudnorm=I=-16:TP=-1.5:LRA=11')
    return ext


_PROXY_LOCK = threading.Lock()


def vd_proxy(f, alt=540):
    """Cópia leve (540p H.264) para a prévia, para formatos que o navegador não toca (HEVC, MOV antigos, MKV...)."""
    exe = vd_ffmpeg()
    if not exe:
        raise ValueError('O FFmpeg ainda não está instalado.')
    st = f.stat()
    h = hashlib.sha1(('%s|%d|%d' % (f, st.st_size, st.st_mtime)).encode('utf-8', 'replace')).hexdigest()[:16]
    pasta_p = DADOS / 'proxy'
    pasta_p.mkdir(parents=True, exist_ok=True)
    alt = alt if alt in (360, 540, 720, 1080) else 540
    sufixo = ('' if alt == 540 else '_%d' % alt) + '_k'
    dest = pasta_p / (h + sufixo + '.mp4')
    with _PROXY_LOCK:
      if not dest.is_file():
        tmp = pasta_p / (h + sufixo + '.tmp.mp4')
        r = subprocess.run([exe, '-v', 'error', '-i', str(f), '-vf', 'scale=-2:%d' % alt, '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '28' if alt <= 540 else '24', '-g', '8', '-keyint_min', '8', '-sc_threshold', '0',
                            '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart', '-y', str(tmp)],
                           capture_output=True, text=True, timeout=1800, errors='replace', **_SEM_JANELA)
        if r.returncode != 0:
            raise ValueError('Não consegui preparar a prévia: ' + (r.stderr or '')[-200:])
        tmp.replace(dest)
    return dest


def vd_reverso(f, ini, fim):
    """Prévia leve (540p) do trecho tocando de trás para frente."""
    exe = vd_ffmpeg()
    if not exe:
        raise ValueError('O FFmpeg ainda não está instalado.')
    ini, fim = max(0.0, float(ini)), float(fim)
    if fim - ini < 0.1:
        raise ValueError('Trecho muito curto.')
    if fim - ini > 180:
        raise ValueError('Para a prévia invertida o trecho precisa ter até 3 minutos.')
    st = f.stat()
    h = hashlib.sha1(('rev|%s|%d|%d|%.2f|%.2f' % (f, st.st_size, st.st_mtime, ini, fim)).encode('utf-8', 'replace')).hexdigest()[:16]
    pasta_p = DADOS / 'proxy'
    pasta_p.mkdir(parents=True, exist_ok=True)
    dest = pasta_p / ('r' + h + '.mp4')
    if not dest.is_file():
        tmp = pasta_p / ('r' + h + '.tmp.mp4')
        base = [exe, '-v', 'error', '-ss', '%.3f' % ini, '-t', '%.3f' % (fim - ini), '-i', str(f)]
        cod = ['-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '28', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', '-y', str(tmp)]
        r = subprocess.run(base + ['-vf', 'scale=-2:540,reverse', '-af', 'areverse', '-c:a', 'aac', '-b:a', '96k'] + cod, capture_output=True, text=True, timeout=1800, errors='replace', **_SEM_JANELA)
        if r.returncode != 0:
            r = subprocess.run(base + ['-vf', 'scale=-2:540,reverse', '-an'] + cod, capture_output=True, text=True, timeout=1800, errors='replace', **_SEM_JANELA)
        if r.returncode != 0:
            raise ValueError('Não consegui preparar a prévia invertida: ' + (r.stderr or '')[-200:])
        tmp.replace(dest)
    return dest


def escolher_midia(tipo, inicial=''):
    filtros = {'audio': "[('Músicas','*.mp3 *.m4a *.aac *.wav *.ogg *.flac *.wma *.opus'),('Todos os arquivos','*.*')]",
               'midia': "[('Vídeos e fotos','*.mp4 *.mov *.m4v *.mkv *.avi *.webm *.mts *.m2ts *.mpg *.mpeg *.3gp *.wmv *.jpg *.jpeg *.png *.webp *.cr2 *.cr3 *.nef *.arw *.dng'),('Todos os arquivos','*.*')]"}
    codigo = ("import tkinter as tk, json\nfrom tkinter import filedialog\nr=tk.Tk();r.withdraw()\ntry:\n r.attributes('-topmost',True)\nexcept Exception:\n pass\n"
              "fs=filedialog.askopenfilenames(initialdir=%r,title='Escolha os arquivos',filetypes=%s)\nprint(json.dumps(list(fs)))\n"
              % (inicial if inicial and os.path.isdir(inicial) else '', filtros['audio' if tipo == 'audio' else 'midia']))
    r = subprocess.run([sys.executable, '-c', codigo], capture_output=True, text=True, timeout=600)
    if r.returncode != 0 and os.name == 'nt':
        flt = ('Músicas|*.mp3;*.m4a;*.aac;*.wav;*.ogg;*.flac;*.wma;*.opus|Todos os arquivos|*.*' if tipo == 'audio' else
               'Vídeos e fotos|*.mp4;*.mov;*.m4v;*.mkv;*.avi;*.webm;*.mts;*.m2ts;*.mpg;*.mpeg;*.3gp;*.wmv;*.jpg;*.jpeg;*.png;*.webp;*.cr2;*.cr3;*.nef;*.arw;*.dng|Todos os arquivos|*.*')
        lista = _ps_dialogo('arquivos', inicial, 'Escolha os arquivos', flt)
    elif r.returncode != 0:
        raise RuntimeError('O seletor de arquivos não está disponível neste computador. Use "Escolher a pasta".')
    else:
        linhas = [x for x in (r.stdout or '').strip().splitlines() if x.strip()]
        lista = json.loads(linhas[-1]) if linhas else []
    if not lista:
        return {'pasta': '', 'nomes': []}
    pasta = collections.Counter(os.path.dirname(x) for x in lista).most_common(1)[0][0]
    return {'pasta': os.path.normpath(pasta), 'nomes': [os.path.basename(x) for x in lista if os.path.dirname(x) == pasta and vd_tipo(x)]}


# ---------------- ONDA SONORA, BATIDAS, LEGENDAS POR VOZ, LUTs ----------------
VD_ONDA = collections.OrderedDict()


def _vd_pcm(f, sr, ini=0.0, dur=0.0):
    exe = vd_ffmpeg()
    if not exe:
        raise ValueError('O FFmpeg ainda não está instalado.')
    cmd = [exe, '-v', 'error', '-nostdin']
    if ini > 0:
        cmd += ['-ss', '%.3f' % ini]
    if dur > 0:
        cmd += ['-t', '%.3f' % dur]
    cmd += ['-i', str(f), '-vn', '-ac', '1', '-ar', str(sr), '-f', 's16le', '-']
    r = subprocess.run(cmd, capture_output=True, timeout=1800, **_SEM_JANELA)
    return r.stdout or b''


def vd_silencio(f, ini=0.0, fim=0.0, db=-30.0, mind=0.6):
    """Acha os trechos com som de um vídeo (tempos do arquivo original), ignorando os silêncios."""
    exe = vd_ffmpeg()
    if not exe:
        raise ValueError('O FFmpeg ainda não está instalado.')
    db = max(-60.0, min(-10.0, float(db)))
    mind = max(0.2, min(5.0, float(mind)))
    cmd = [exe, '-hide_banner', '-nostdin']
    if ini > 0:
        cmd += ['-ss', '%.3f' % ini]
    if fim > ini:
        cmd += ['-t', '%.3f' % (fim - ini)]
    cmd += ['-i', str(f), '-vn', '-af', 'silencedetect=noise=%.1fdB:d=%.2f' % (db, mind), '-f', 'null', '-']
    r = subprocess.run(cmd, capture_output=True, timeout=1800, **_SEM_JANELA)
    txt = (r.stderr or b'').decode('utf-8', 'replace')
    if 'Audio:' not in txt:
        raise ValueError('Este vídeo não tem áudio.')
    mdur = re.search(r'Duration:\s*(\d+):(\d+):(\d+\.?\d*)', txt)
    total = (fim - ini) if fim > ini else ((int(mdur.group(1)) * 3600 + int(mdur.group(2)) * 60 + float(mdur.group(3))) - ini if mdur else 0.0)
    sil = []
    atual = None
    for ln in txt.splitlines():
        m = re.search(r'silence_start:\s*(-?[\d.]+)', ln)
        if m:
            atual = max(0.0, float(m.group(1)))
        m = re.search(r'silence_end:\s*(-?[\d.]+)', ln)
        if m and atual is not None:
            sil.append((atual, float(m.group(1))))
            atual = None
    if atual is not None:
        sil.append((atual, total))
    som = []
    pos = 0.0
    for a, b in sil:
        if a > pos + 0.05:
            som.append((pos, a))
        pos = max(pos, b)
    if total > pos + 0.05:
        som.append((pos, total))
    return {'trechos': [[round(ini + a, 3), round(ini + b, 3)] for a, b in som], 'total': round(total, 3), 'silencios': len(sil)}


def vd_onda(f, pps=20):
    """Picos de volume do arquivo inteiro (pps valores por segundo, de 0 a 1) para desenhar a forma de onda."""
    pps = max(2, min(100, int(pps)))
    st = f.stat()
    chave = '%s|%d|%d|%d' % (f, st.st_size, st.st_mtime, pps)
    if chave in VD_ONDA:
        VD_ONDA.move_to_end(chave)
        return VD_ONDA[chave]
    sr = 8000
    raw = _vd_pcm(f, sr)
    n = len(raw) // 2
    passo = max(1, sr // pps)
    picos = []
    if n:
        if _cv_carregar():
            a = np.frombuffer(raw[:n * 2], dtype='<i2').astype(np.int32)
            m = (len(a) // passo) * passo
            if m:
                pk = np.abs(a[:m]).reshape(-1, passo).max(axis=1)
                picos = [round(float(x) / 32768.0, 3) for x in pk]
            if len(a) > m:
                picos.append(round(float(np.abs(a[m:]).max()) / 32768.0, 3))
        else:
            import array
            a = array.array('h')
            a.frombytes(raw[:n * 2])
            for i in range(0, n, passo):
                blk = a[i:i + passo]
                picos.append(round(max(max(blk), -min(blk)) / 32768.0, 3))
    res = {'pps': pps, 'dur': round(n / float(sr), 3), 'p': picos}
    VD_ONDA[chave] = res
    while len(VD_ONDA) > 40:
        VD_ONDA.popitem(last=False)
    return res


def vd_batidas(f):
    """Descobre o andamento (BPM) e os tempos das batidas de uma música."""
    if not _cv_carregar():
        raise ValueError('Para achar as batidas é preciso o numpy (instalado junto com o OpenCV).')
    sr, hop, win = 11025, 256, 1024
    raw = _vd_pcm(f, sr, 0, 600)
    x = np.frombuffer(raw[:len(raw) // 2 * 2], dtype='<i2').astype(np.float32) / 32768.0
    if len(x) < sr * 4:
        raise ValueError('Música muito curta para achar as batidas.')
    nf = (len(x) - win) // hop
    w = np.hanning(win).astype(np.float32)
    idx = np.arange(win)[None, :] + hop * np.arange(nf)[:, None]
    mag = np.abs(np.fft.rfft(x[idx] * w[None, :], axis=1))
    mag = np.log1p(mag * 20.0)
    fluxo = np.maximum(0, mag[1:] - mag[:-1])[:, :200].sum(axis=1)
    fps = sr / float(hop)
    k = int(fps * 0.5)
    base = np.convolve(fluxo, np.ones(k) / k, mode='same')
    env = np.maximum(0, fluxo - base)
    if env.max() <= 0:
        raise ValueError('Não achei batidas nessa música.')
    env = env / env.max()
    melhor = (-1, 120.0, 0.0)
    for bpm in np.arange(70.0, 181.0, 0.5):
        per = fps * 60.0 / bpm
        peso = float(np.exp(-0.5 * (np.log2(bpm / 120.0) / 0.7) ** 2))
        nb = int((len(env) - per) / per)
        if nb < 8:
            continue
        for fase in np.arange(0, per, max(1.0, per / 24.0)):
            pos = (fase + per * np.arange(nb)).astype(int)
            pos = pos[pos < len(env)]
            sc = float(env[pos].mean()) * peso
            if sc > melhor[0]:
                melhor = (sc, float(bpm), float(fase))
    _, bpm, fase = melhor
    per = fps * 60.0 / bpm
    dur = len(x) / float(sr)
    batidas = []
    t = fase / fps + win / 2.0 / sr
    while t < dur:
        batidas.append(round(t, 3))
        t += per / fps
    return {'bpm': round(bpm, 1), 'batidas': batidas, 'dur': round(dur, 2)}


VOZ = {'instalando': False, 'erro': '', 'modelo': None, 'chave': ''}
VOZ_JOBS = {}


def vd_voz_info():
    import importlib.util
    ok = importlib.util.find_spec('faster_whisper') is not None
    gpu = False
    if ok:
        try:
            import ctranslate2
            gpu = ctranslate2.get_cuda_device_count() > 0
        except Exception:  # noqa
            gpu = False
    return {'ok': ok, 'instalando': VOZ['instalando'], 'erro': VOZ['erro'], 'gpu': gpu}


def vd_voz_instalar():
    if vd_voz_info()['ok'] or VOZ['instalando']:
        return vd_voz_info()
    VOZ['instalando'], VOZ['erro'] = True, ''

    def corre():
        try:
            for extra in ([], ['--user']):
                r = subprocess.run([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--quiet'] + extra + ['faster-whisper'],
                                   capture_output=True, text=True, timeout=3600, **_SEM_JANELA)
                if r.returncode == 0:
                    import importlib
                    importlib.invalidate_caches()
                    return
                VOZ['erro'] = ((r.stderr or r.stdout or 'falha ao instalar')[-300:]).strip()
        except Exception as e:  # noqa
            VOZ['erro'] = str(e)
        finally:
            VOZ['instalando'] = False
    threading.Thread(target=corre, daemon=True).start()
    return vd_voz_info()


def _vd_voz_baixa(nome, pasta):
    """Baixa o modelo direto do Hugging Face, sem a biblioteca huggingface_hub (que em alguns Pythons dá o erro
    "open() got an unexpected keyword argument 'metadata_errors'"). Devolve a pasta do modelo."""
    import json as _j
    import urllib.request as _u
    repo = 'Systran/faster-whisper-' + nome
    dest = pasta / ('manual-' + nome)
    dest.mkdir(parents=True, exist_ok=True)
    try:
        with _u.urlopen('https://huggingface.co/api/models/' + repo, timeout=60) as r:
            arqs = [x['rfilename'] for x in _j.loads(r.read().decode('utf-8')).get('siblings', []) if '/' not in x['rfilename'] and x['rfilename'] != '.gitattributes' and not x['rfilename'].lower().endswith('.md')]
    except Exception:  # noqa
        arqs = []
    if not arqs:
        arqs = ['config.json', 'model.bin', 'tokenizer.json', 'vocabulary.txt']
    for f in arqs:
        alvo = dest / f
        if alvo.is_file() and alvo.stat().st_size > 0:
            continue
        try:
            with _u.urlopen('https://huggingface.co/%s/resolve/main/%s' % (repo, f), timeout=120) as r, open(str(alvo) + '.parte', 'wb') as o:
                shutil.copyfileobj(r, o, 1024 * 1024)
            os.replace(str(alvo) + '.parte', str(alvo))
        except Exception as e:  # noqa
            if f in ('config.json', 'model.bin', 'tokenizer.json'):
                raise RuntimeError('Não consegui baixar o modelo de voz (%s): %s' % (f, e))
    return dest


def _vd_voz_modelo(nome):
    from faster_whisper import WhisperModel
    gpu = vd_voz_info()['gpu']
    chave = '%s|%s' % (nome, 'gpu' if gpu else 'cpu')
    if VOZ['modelo'] is not None and VOZ['chave'] == chave:
        return VOZ['modelo']
    pasta = DADOS / 'modelos-voz'
    pasta.mkdir(parents=True, exist_ok=True)
    man = pasta / ('manual-' + nome)

    def abre(alvo, **kw):
        try:
            return WhisperModel(alvo, device='cuda' if gpu else 'cpu', compute_type='float16' if gpu else 'int8', **kw)
        except Exception:  # noqa
            return WhisperModel(alvo, device='cpu', compute_type='int8', **kw)
    try:
        if (man / 'model.bin').is_file():
            m = abre(str(man))
        else:
            m = abre(nome, download_root=str(pasta))
    except Exception:  # noqa
        # biblioteca de download com problema: baixa os arquivos direto e abre a pasta local
        m = abre(str(_vd_voz_baixa(nome, pasta)))
    VOZ['modelo'], VOZ['chave'] = m, chave
    return m


def vd_voz_iniciar(d):
    info = vd_voz_info()
    if not info['ok']:
        raise ValueError('As legendas automáticas ainda não estão instaladas.')
    clips = [c for c in (d.get('clips') or []) if (c.get('src') or {}).get('nome')]
    if not clips:
        raise ValueError('Não há vídeos com som na linha do tempo.')
    modelo = d.get('modelo') if d.get('modelo') in ('tiny', 'base', 'small', 'medium') else 'small'
    idioma = str(d.get('idioma') or 'pt')[:5]
    jid = uuid.uuid4().hex[:10]
    job = {'id': jid, 'estado': 'rodando', 'pct': 0.0, 'etapa': 'Carregando o modelo de voz (na primeira vez baixa o modelo; pode levar alguns minutos)…', 'segmentos': [], 'erro': '', 'parar': False}
    VOZ_JOBS[jid] = job
    for k in list(VOZ_JOBS):
        if len(VOZ_JOBS) > 4 and VOZ_JOBS[k]['estado'] != 'rodando':
            del VOZ_JOBS[k]

    def corre():
        tmp = Path(tempfile.mkdtemp(prefix='vz_'))
        try:
            m = _vd_voz_modelo(modelo)
            for i, c in enumerate(clips):
                if job['parar']:
                    break
                job['etapa'] = 'Ouvindo o clipe %d de %d…' % (i + 1, len(clips))
                f = _vd_arq(c['src'].get('pasta'), c['src'].get('nome'))
                ini, fim = float(c.get('ini') or 0), float(c.get('fim') or 0)
                wav = tmp / ('a%d.wav' % i)
                cmd = [vd_ffmpeg(), '-v', 'error', '-nostdin', '-ss', '%.3f' % ini] + (['-t', '%.3f' % (fim - ini)] if fim > ini else []) + \
                      ['-i', str(f), '-vn', '-ac', '1', '-ar', '16000', '-y', str(wav)]
                subprocess.run(cmd, capture_output=True, timeout=1800, **_SEM_JANELA)
                if wav.is_file():
                    try:
                        segs, _inf = m.transcribe(str(wav), language=idioma, vad_filter=True)
                        segs = list(segs)
                    except Exception:  # noqa
                        # o filtro de silêncio (onnxruntime) pode falhar em alguns computadores: tenta sem ele
                        segs, _inf = m.transcribe(str(wav), language=idioma, vad_filter=False)
                        segs = list(segs)
                    for sg in segs:
                        t = (sg.text or '').strip()
                        if t:
                            job['segmentos'].append({'cid': c.get('id'), 'ini': round(float(sg.start), 2), 'fim': round(float(sg.end), 2), 't': t})
                job['pct'] = round((i + 1) * 100.0 / len(clips), 1)
            job['estado'] = 'parado' if job['parar'] else 'pronto'
        except Exception as e:  # noqa
            import traceback as _tb
            tr = _tb.format_exc()
            try:
                (DADOS / 'erro-legenda.txt').write_text(tr, encoding='utf-8')
            except Exception:  # noqa
                pass
            # mostra no aviso também ONDE o erro aconteceu (arquivo e linha), para eu poder achar a causa
            onde = ' | '.join('%s:%s' % (os.path.basename(f.filename), f.lineno) for f in _tb.extract_tb(e.__traceback__)[-3:])
            job['estado'], job['erro'] = 'erro', (str(e)[:200] + ' [' + onde + ']')[:400]
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    threading.Thread(target=corre, daemon=True).start()
    return {'id': jid}


def vd_voz_status(jid):
    j = VOZ_JOBS.get(jid)
    if not j:
        raise ValueError('Tarefa não encontrada.')
    return {k: v for k, v in j.items() if k != 'parar'}


def _lut_look(nome, r, g, b):
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b

    def curva(v, k):
        return 0.5 + (v - 0.5) * k

    def sat(r, g, b, k):
        y2 = 0.2126 * r + 0.7152 * g + 0.0722 * b
        return y2 + (r - y2) * k, y2 + (g - y2) * k, y2 + (b - y2) * k
    if nome == 'dourado':
        r, g, b = r * 1.08 + 0.02, g * 1.02 + 0.01, b * 0.88
        r, g, b = sat(curva(r, 1.08), curva(g, 1.08), curva(b, 1.08), 1.08)
    elif nome == 'cinema':
        s = 1 - y
        r, g, b = r - 0.05 * s + 0.07 * y, g + 0.02 * s, b + 0.07 * s - 0.06 * y
        r, g, b = sat(curva(r, 1.15), curva(g, 1.15), curva(b, 1.15), 0.9)
    elif nome == 'pb':
        r = g = b = curva(y, 1.2)
    elif nome == 'matte':
        r, g, b = [0.07 + v * 0.9 for v in (r, g, b)]
        r, g, b = sat(r, g, b, 0.85)
    elif nome == 'rosa':
        r, g, b = r + 0.05, g - 0.01, b + 0.035
        r, g, b = sat(r + 0.03, g + 0.03, b + 0.03, 1.05)
    elif nome == 'frio':
        r, g, b = r - 0.05, g + 0.0, b + 0.07
        r, g, b = sat(curva(r, 1.06), curva(g, 1.06), curva(b, 1.06), 0.95)
    elif nome == 'vivido':
        r, g, b = sat(curva(r, 1.12), curva(g, 1.12), curva(b, 1.12), 1.35)
    elif nome == 'oliva':
        r, g, b = r * 0.97, g + 0.03, b * 0.86
        r, g, b = sat(r, g, b, 0.9)
    elif nome == 'sepia':
        r, g, b = y * 1.1 + 0.05, y * 0.95 + 0.02, y * 0.75
    return r, g, b


VD_LUTS = [('dourado', 'Dourado de casamento'), ('cinema', 'Cinema (azul e laranja)'), ('pb', 'Preto e branco com contraste'), ('matte', 'Matte desbotado'),
           ('rosa', 'Rosa romântico'), ('frio', 'Frio azulado'), ('vivido', 'Vívido'), ('oliva', 'Verde oliva'), ('sepia', 'Sépia')]


def vd_lut_arquivo(pasta, nome, quant):
    """Gera um arquivo .cube (LUT 3D) do 'look' pedido, misturado com a imagem original na intensidade quant (0 a 100)."""
    a = max(0.0, min(1.0, float(quant) / 100.0))
    n = 17
    dest = Path(pasta) / ('lut_%s_%d.cube' % (nome, int(a * 100)))
    linhas = ['TITLE "%s"' % nome, 'LUT_3D_SIZE %d' % n]
    for bi in range(n):
        for gi in range(n):
            for ri in range(n):
                r, g, b = ri / (n - 1.0), gi / (n - 1.0), bi / (n - 1.0)
                r2, g2, b2 = _lut_look(nome, r, g, b)
                o = [max(0.0, min(1.0, v0 + (v1 - v0) * a)) for v0, v1 in ((r, r2), (g, g2), (b, b2))]
                linhas.append('%.5f %.5f %.5f' % tuple(o))
    dest.write_text('\n'.join(linhas) + '\n', encoding='ascii')
    return dest.name


VD_GPU_DEF = [('nvenc', 'Placa NVIDIA (NVENC)', 'h264_nvenc', 'hevc_nvenc'), ('qsv', 'Intel (Quick Sync)', 'h264_qsv', 'hevc_qsv'),
              ('amf', 'Placa AMD (AMF)', 'h264_amf', 'hevc_amf'), ('videotoolbox', 'Apple (VideoToolbox)', 'h264_videotoolbox', 'hevc_videotoolbox')]


def vd_gpu(recarregar=False):
    """Descobre quais codificadores de placa de vídeo realmente funcionam neste computador (testa de verdade)."""
    if VD.get('gpu') is not None and not recarregar:
        return VD['gpu']
    exe = vd_ffmpeg()
    if not exe:
        return {'lista': [], 'ok': False}
    try:
        txt = subprocess.run([exe, '-hide_banner', '-encoders'], capture_output=True, text=True, timeout=30, errors='replace', **_SEM_JANELA).stdout
    except Exception:  # noqa
        txt = ''
    lista = []
    for gid, nome, h264, hevc in VD_GPU_DEF:
        if h264 not in txt:
            continue
        try:
            r = subprocess.run([exe, '-hide_banner', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=640x360:r=30:d=0.5', '-c:v', h264, '-pix_fmt', 'yuv420p', '-f', 'null', '-'],
                               capture_output=True, text=True, timeout=40, errors='replace', **_SEM_JANELA)
            ok = r.returncode == 0
        except Exception:  # noqa
            ok = False
        if ok:
            ok265 = hevc in txt
            if ok265:
                try:
                    r = subprocess.run([exe, '-hide_banner', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=640x360:r=30:d=0.5', '-c:v', hevc, '-pix_fmt', 'yuv420p', '-f', 'null', '-'],
                                       capture_output=True, text=True, timeout=40, errors='replace', **_SEM_JANELA)
                    ok265 = r.returncode == 0
                except Exception:  # noqa
                    ok265 = False
            lista.append({'id': gid, 'nome': nome, 'h264': h264, 'hevc': hevc if ok265 else ''})
    VD['gpu'] = {'lista': lista, 'ok': True}
    return VD['gpu']


def vd_cod_gpu(g, codec, qual):
    """Argumentos de codificação por placa de vídeo para o codificador g (item de vd_gpu)."""
    h265 = codec == 'h265'
    enc = g['hevc'] if h265 else g['h264']
    if not enc:
        return None
    crf = {'maxima': 14, 'alta': 18, 'rapida': 23}.get(qual, 18)
    if g['id'] == 'nvenc':
        a = ['-c:v', enc, '-preset', {'rapida': 'p3', 'alta': 'p5', 'maxima': 'p7'}.get(qual, 'p5'), '-rc', 'vbr', '-cq', str(crf + (6 if h265 else 3)), '-b:v', '0']
    elif g['id'] == 'qsv':
        a = ['-c:v', enc, '-global_quality', str(crf + (6 if h265 else 4)), '-preset', {'rapida': 'veryfast', 'alta': 'medium', 'maxima': 'slower'}.get(qual, 'medium')]
    elif g['id'] == 'amf':
        a = ['-c:v', enc, '-quality', {'rapida': 'speed', 'alta': 'balanced', 'maxima': 'quality'}.get(qual, 'balanced'), '-rc', 'cqp',
             '-qp_i', str(crf + 2), '-qp_p', str(crf + 4), '-qp_b', str(crf + 6)]
    else:
        a = ['-c:v', enc, '-q:v', {'rapida': '55', 'alta': '70', 'maxima': '80'}.get(qual, '70'), '-allow_sw', '1']
    if h265:
        a += ['-tag:v', 'hvc1']
    return a


def _vd_cor(h, padrao='000000'):
    h = str(h or '').lstrip('#')
    return h if re.fullmatch(r'[0-9a-fA-F]{6}', h) else padrao


def _vd_atempo(v):
    cadeia = []
    while v > 2.0:
        cadeia.append('atempo=2.0')
        v /= 2.0
    while v < 0.5:
        cadeia.append('atempo=0.5')
        v *= 2.0
    cadeia.append('atempo=%.4f' % v)
    return ','.join(cadeia)


def _vd_efeito_cor(c):
    c = c or {}
    fl = []
    br, co, sa, te = (float(c.get(k, 0) or 0) for k in ('br', 'co', 'sa', 'te'))
    if br or co or sa:
        fl.append('eq=brightness=%.3f:contrast=%.3f:saturation=%.3f' % (max(-0.5, min(0.5, br / 250.0)), max(0.4, min(1.8, 1 + co / 200.0)), max(0.0, min(2.5, 1 + sa / 100.0))))
    if te:
        fl.append('colorbalance=rs=%.3f:bs=%.3f:rm=%.3f:bm=%.3f' % (te / 400.0, -te / 400.0, te / 300.0, -te / 300.0))
    if c.get('bw'):
        fl.append('hue=s=0')
    hue = float(c.get('hue', 0) or 0)
    if hue:
        fl.append('hue=h=%.1f' % (max(-100.0, min(100.0, hue)) * 0.6))
    bk, sh_, hi, wh = (float(c.get(k, 0) or 0) / 100.0 for k in ('bk', 'sh', 'hi', 'wh'))
    if bk or sh_ or hi or wh:
        # curva de tons: Pretos, Sombra, Destacar e Brancos (mesmos pontos da prévia)
        cl = lambda v, a_, b_: max(a_, min(b_, v))
        pts = [(0.0, cl(bk * .12, 0, .3)), (.25, cl(.25 + sh_ * .12, .05, .45)), (.75, cl(.75 + hi * .12, .55, .95))]
        pts += [(1 - wh * .12, 1.0), (1.0, 1.0)] if wh > 0 else [(1.0, cl(1 + wh * .15, .7, 1))]
        fl.append("curves=all='%s'" % ' '.join('%.3f/%.3f' % p_ for p_ in pts))
    vig, bl, sh, gr = (float(c.get(k, 0) or 0) for k in ('vig', 'blur', 'sharp', 'grain'))
    if sh:
        fl.append('unsharp=5:5:%.2f:5:5:0' % (max(0.0, min(100.0, sh)) / 100.0 * 2.0))
    if bl:
        fl.append('gblur=sigma=%.2f' % (max(0.0, min(100.0, bl)) / 100.0 * 12.0))
    if vig:
        fl.append('vignette=a=%.4f' % (1.5708 - 1.2566 * max(0.0, min(100.0, vig)) / 100.0))
    if gr:
        fl.append('noise=alls=%d:allf=t' % int(max(0.0, min(100.0, gr)) / 100.0 * 30))
    return fl


VD_XF = {'fade', 'fadeblack', 'fadewhite', 'fadegrays', 'dissolve', 'wipeleft', 'wiperight', 'wipeup', 'wipedown', 'slideleft', 'slideright', 'slideup', 'slidedown', 'smoothleft', 'smoothright', 'smoothup', 'smoothdown', 'circleopen', 'circleclose', 'circlecrop', 'rectcrop', 'zoomin', 'radial', 'pixelize', 'vertopen', 'vertclose', 'horzopen', 'horzclose', 'diagtl', 'diagtr', 'diagbl', 'diagbr', 'hlslice', 'hrslice', 'vuslice', 'vdslice', 'hblur', 'squeezeh', 'squeezev', 'distance', 'coverleft', 'coverright', 'revealleft', 'revealright'}


# ---- Transições criativas ("efeitos especiais"): expressões do xfade (transition=custom), calculadas pixel a pixel ----
# Observação: o xfade com expressão usa registradores (st/ld) que não são seguros com várias threads; por isso o FFmpeg
# roda com -filter_complex_threads 1 quando uma dessas transições é usada.
def _vx_sa(x,y): return 'if(eq(PLANE,0),a0(%s,%s),if(eq(PLANE,1),a1(%s,%s),a2(%s,%s)))'%(x,y,x,y,x,y)
def _vx_sb(x,y): return 'if(eq(PLANE,0),b0(%s,%s),if(eq(PLANE,1),b1(%s,%s),b2(%s,%s)))'%(x,y,x,y,x,y)
_vx_F=lambda x:'((%s)-floor(%s))'%(x,x)
# registros: 0=t 1=u 2=v 3=ar 4=e(suave)
_vx_PRE='st(0,1-P);st(1,X/W);st(2,Y/H);st(3,W/H);st(4,ld(0)*ld(0)*(3-2*ld(0)));'
def _vx_mix(a,b,e='ld(4)'): return 'lerp(%s,%s,%s)'%(a,b,e)
def _vx_clamp(x): return 'clip(%s,0,1)'%x
def _x_ondas():
    d='0.04*sin(ld(2)*40+ld(0)*14)*sin(PI*ld(0))'
    return _vx_PRE+'st(5,(ld(1)+%s)*W);'%d+_vx_mix(_vx_sa('ld(5)','Y'),_vx_sb('ld(5)','Y'))
def _x_redemoinho():
    # px,py em espaço com proporção; gira por ang
    s=_vx_PRE+'st(5,(ld(1)-0.5)*ld(3));st(6,ld(2)-0.5);st(7,7*sin(PI*ld(0))*(1-min(hypot(ld(5),ld(6))*1.4,1)));'
    s+='st(8,(0.5+(ld(5)*cos(ld(7))-ld(6)*sin(ld(7)))/ld(3))*W);st(9,(0.5+ld(5)*sin(ld(7))+ld(6)*cos(ld(7)))*H);'
    return s+_vx_mix(_vx_sa('ld(8)','ld(9)'),_vx_sb('ld(8)','ld(9)'))
def _x_zoomblur():
    s=_vx_PRE+'st(5,0.35*sin(PI*ld(0)));'
    def amostra(f,k):
        z='(1-ld(5)*%s)'%k
        return f('(0.5+(ld(1)-0.5)*%s)*W'%z,'(0.5+(ld(2)-0.5)*%s)*H'%z)
    ks=('0','0.5','1')
    A3='(%s)/3'%'+'.join(amostra(_vx_sa,k) for k in ks)
    B3='(%s)/3'%'+'.join(amostra(_vx_sb,k) for k in ks)
    # só borra o lado que predomina (metade das amostras: mais rápido)
    return s+'if(lt(ld(4),0.5),%s,%s)'%(_vx_mix(A3,amostra(_vx_sb,'0')),_vx_mix(amostra(_vx_sa,'0'),B3))
def _x_glitch():
    s=_vx_PRE+'st(5,floor(ld(2)*24));st(6,%s);'%_vx_F('sin(ld(5)*12.9898+floor(ld(0)*20)*78.233)*43758.5453')
    s+='st(7,(ld(1)+(ld(6)-0.5)*0.3*sin(PI*ld(0)))*W);'
    return s+'if(lt(%s,ld(0)),%s,%s)'%(_vx_F('ld(6)*7.7'),_vx_sb('ld(7)','Y'),_vx_sa('ld(7)','Y'))
def _x_girar():
    s=_vx_PRE+'st(5,(ld(1)-0.5)*ld(3));st(6,ld(2)-0.5);'
    xy=lambda: ('(0.5+(ld(5)*cos(ld(7))-ld(6)*sin(ld(7)))/ld(8)/ld(3))*W','(0.5+(ld(5)*sin(ld(7))+ld(6)*cos(ld(7)))/ld(8))*H')
    s+='st(7,ld(4)*1.2);st(8,1+2*ld(4));st(9,%s);'%_vx_sa(*xy())
    s+='st(7,-(1-ld(4))*1.2);st(8,1+2*(1-ld(4)));'
    return s+_vx_mix('ld(9)',_vx_sb(*xy()))
def _x_persianas():
    return _vx_PRE+'if(lt(%s,ld(0)),%s,%s)'%(_vx_F('ld(2)*10'),_vx_sb('X','Y'),_vx_sa('X','Y'))
def _x_xadrez():
    s=_vx_PRE+'st(5,floor(ld(1)*ld(3)*10)+floor(ld(2)*10));st(6,ld(5)-2*floor(ld(5)/2));'
    s+='st(7,%s);'%_vx_clamp('ld(0)*1.6-0.6*ld(6)')
    s+='st(8,max(abs(%s-0.5),abs(%s-0.5)));'%(_vx_F('ld(1)*ld(3)*10'),_vx_F('ld(2)*10'))
    return s+'if(lte(ld(8),ld(7)*0.5),%s,%s)'%(_vx_sb('X','Y'),_vx_sa('X','Y'))
def _x_bolhas():
    s=_vx_PRE+'st(5,floor(ld(1)*ld(3)*8));st(6,floor(ld(2)*8));'
    s+='st(7,%s*0.4);'%_vx_F('sin(ld(5)*12.9898+ld(6)*78.233)*43758.5453')
    s+='st(7,%s);'%_vx_clamp('(ld(0)-ld(7))/0.6')
    s+='st(8,hypot(%s-0.5,%s-0.5));'%(_vx_F('ld(1)*ld(3)*8'),_vx_F('ld(2)*8'))
    return s+'if(lt(ld(8),ld(7)*0.72),%s,%s)'%(_vx_sb('X','Y'),_vx_sa('X','Y'))
def _x_coracao():
    s=_vx_PRE+'st(5,2.27/(ld(0)*1.9+0.001));st(6,(ld(1)-0.5)*ld(3)*ld(5));st(7,-(ld(2)-0.5)*ld(5)+0.14);'
    s+='st(8,pow(ld(6)*ld(6)+ld(7)*ld(7)-1,3)-ld(6)*ld(6)*pow(ld(7),3));'
    s+='st(9,if(lt(ld(8),0),1,0));'
    s+='st(9,%s);'%'lerp(ld(9),1,clip((ld(0)-0.85)/0.15,0,1))'
    return s+'lerp(%s,%s,ld(9))'%(_vx_sa('X','Y'),_vx_sb('X','Y'))
def _x_flor():
    s=_vx_PRE+'st(5,(ld(1)-0.5)*ld(3));st(6,ld(2)-0.5);'
    s+='st(7,1.15*ld(0)*(1+0.45*sin(PI*ld(0))*cos(6*atan2(ld(6),ld(5))+3*ld(0))));'
    return s+'if(lt(hypot(ld(5),ld(6)),ld(7)),%s,%s)'%(_vx_sb('X','Y'),_vx_sa('X','Y'))
VD_XEXPR = {k[3:]: v() for k, v in list(globals().items()) if k.startswith('_x_')}

VD_XF |= {'wipetl', 'wipetr', 'wipebl', 'wipebr', 'coverup', 'coverdown', 'revealup', 'revealdown', 'fadefast', 'fadeslow', 'hlwind', 'hrwind', 'vuwind', 'vdwind'}
VD_XF |= {'x_' + k for k in VD_XEXPR}


def vd_monta(d, s, ent, tmp):
    """Monta os argumentos do FFmpeg para UM tamanho de saída. d = projeto; s = saída (tamanho, caixa do vídeo, moldura)."""
    W, H = int(s['w']) // 2 * 2, int(s['h']) // 2 * 2
    bx = s.get('box') or {'x': 0, 'y': 0, 'w': W, 'h': H}
    bw, bh = max(2, int(bx['w']) // 2 * 2), max(2, int(bx['h']) // 2 * 2)
    px, py = int(bx['x']), int(bx['y'])
    fps = int(max(15, min(60, int(d.get('fps') or 30))))
    bg = _vd_cor(d.get('bg'), '000000')
    contain = d.get('fit') == 'contain'
    clips = d['clips']
    args, fl, durs = [], [], []
    fx_pend = []
    for i, c in enumerate(clips):
        caminho = c['_arq']
        if c.get('tipo') == 'vazio':
            dur = max(0.5, float(c.get('dur') or 1))
            args += ['-f', 'lavfi', '-t', '%.3f' % dur, '-i', 'color=c=%s:s=%dx%d:r=%d' % (bg, bw, bh, fps)]
            durs.append(dur)
            fl.append('[%d:v]setsar=1,format=yuv420p,setpts=PTS-STARTPTS[v%d]' % (i, i))
            fl.append('anullsrc=r=48000:cl=stereo,atrim=duration=%.3f[a%d]' % (dur, i))
            continue
        vel = max(0.25, min(4.0, float(c.get('vel') or 1)))
        if c['tipo'] == 'foto':
            dur = max(0.5, float(c.get('dur') or 4))
            zoom = c.get('zoom') or 'in'
            if zoom in ('in', 'out'):
                args += ['-i', caminho]
            else:
                args += ['-loop', '1', '-framerate', str(fps), '-t', '%.3f' % dur, '-i', caminho]
        else:
            ini, fim = float(c.get('ini') or 0), float(c.get('fim') or 0)
            if fim <= ini:
                fim = ini + 1
            dur = (fim - ini) / vel
            args += (['-hwaccel', 'auto'] if d.get('_hwdec') else []) + ['-ss', '%.3f' % ini, '-t', '%.3f' % (fim - ini), '-i', caminho]
        durs.append(dur)
        cor = _vd_efeito_cor(c.get('cor'))
        if c.get('_lutf'):
            cor = ['lut3d=file=%s:interp=tetrahedral' % c['_lutf']] + cor
        if c['tipo'] == 'foto' and (c.get('zoom') or 'in') in ('in', 'out'):
            n = int(round(dur * fps)) + 1
            z = ('1+0.15*on/%d' % n) if (c.get('zoom') or 'in') == 'in' else ('1.15-0.15*on/%d' % n)
            cad = ['scale=%d:%d:force_original_aspect_ratio=increase' % (bw * 2, bh * 2), 'crop=%d:%d' % (bw * 2, bh * 2),
                   "zoompan=z='%s':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=%d:s=%dx%d:fps=%d" % (z, n, bw, bh, fps)]
            if contain:
                cad = ['scale=%d:%d:force_original_aspect_ratio=decrease' % (bw, bh), 'pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=%s' % (bw, bh, bg)]
                cad = cad + ['loop=loop=%d:size=1:start=0' % (n - 1), 'fps=%d' % fps]
        else:
            cad = []
            if c['tipo'] == 'video':
                est = []
                if c.get('_trf'):
                    est = ['vidstabtransform=input=%s:smoothing=12:zoom=1' % c['_trf'], 'unsharp=5:5:0.6:3:3:0.3']
                elif c.get('stab'):
                    est = ['deshake']
                mov = ['minterpolate=fps=%d:mi_mode=mci:mc_mode=aobmc:vsbmc=1' % fps] if (c.get('suave') and vel < 0.99) else []
                cad += ['setpts=PTS-STARTPTS'] + est + (['reverse', 'setpts=PTS-STARTPTS'] if c.get('rev') else []) + ['setpts=PTS/%.4f' % vel] + mov + ['fps=%d' % fps]
            if contain:
                cad += ['scale=%d:%d:force_original_aspect_ratio=decrease' % (bw, bh), 'pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=%s' % (bw, bh, bg)]
            else:
                cad += ['scale=%d:%d:force_original_aspect_ratio=increase' % (bw, bh), 'crop=%d:%d' % (bw, bh)]
        esp = str(c.get('esp') or '')
        if 'h' in esp:
            cad.append('hflip')
        if 'v' in esp:
            cad.append('vflip')
        try:
            esc = max(0.3, min(4.0, float(c.get('esc') or 1)))
        except (TypeError, ValueError):
            esc = 1.0
        if abs(esc - 1) > 0.01:
            sw, sh = max(2, int(bw * esc) // 2 * 2), max(2, int(bh * esc) // 2 * 2)
            cad.append('scale=%d:%d' % (sw, sh))
            cad.append(('crop=%d:%d' % (bw, bh)) if esc > 1 else ('pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=%s' % (bw, bh, bg)))
        cad += ['setsar=1'] + cor + ['format=yuv420p']
        fxinfo = None
        fxc = c.get('fx') or {}
        if fxc.get('id') in VD_FX_IDS:
            try:
                fxop = max(0.05, min(1.0, float(fxc.get('op', 60)) / 100.0))
            except (TypeError, ValueError):
                fxop = 0.6
            fxinfo = _vd_fx(fxc['id'], bw, bh, fps, fxop)
            if fxinfo and fxinfo[1] == 'cadeia':
                cad += fxinfo[2] + ['format=yuv420p']
                fxinfo = None
        if c['tipo'] == 'foto':
            cad.append('trim=duration=%.3f' % dur)
        cad.append('setpts=PTS-STARTPTS')
        fi_c, fo_c = max(0.0, float(c.get('fi') or 0)), max(0.0, float(c.get('fo') or 0))
        if fi_c > 0.02:
            cad.append('fade=t=in:st=0:d=%.2f' % min(fi_c, dur / 2))
        if fo_c > 0.02:
            cad.append('fade=t=out:st=%.3f:d=%.2f' % (max(0.0, dur - min(fo_c, dur / 2)), min(fo_c, dur / 2)))
        if fxinfo:
            fx_pend.append((i, fxinfo, fxop, dur))
            fl.append('[%d:v]%s[vp%d]' % (i, ','.join(cad), i))
        else:
            fl.append('[%d:v]%s[v%d]' % (i, ','.join(cad), i))
        if c['tipo'] == 'video' and c.get('audio') and not c.get('mudo'):
            vol = max(0.0, min(3.0, float(c.get('vol', 1) if c.get('vol') is not None else 1)))
            ext = []
            if c.get('voz'):
                ext.append('highpass=f=90')
            if c.get('ruido'):
                ext.append('afftdn=nr=%d:nf=-35' % max(6, min(40, int(c.get('ruido') if not isinstance(c.get('ruido'), bool) else 15))))
            gr_, ag_ = float(c.get('graves') or 0), float(c.get('agudos') or 0)
            if gr_:
                ext.append('bass=g=%.1f' % max(-15.0, min(15.0, gr_)))
            if ag_:
                ext.append('treble=g=%.1f' % max(-15.0, min(15.0, ag_)))
            if c.get('norm'):
                ext.append('loudnorm=I=-16:TP=-1.5:LRA=11')
            afi = fi_c if c.get('afi') is None else max(0.0, float(c.get('afi') or 0))
            afo = fo_c if c.get('afo') is None else max(0.0, float(c.get('afo') or 0))
            fa = []
            if afi > 0.02:
                fa.append('afade=t=in:st=0:d=%.2f' % min(afi, dur / 2))
            if afo > 0.02:
                fa.append('afade=t=out:st=%.3f:d=%.2f' % (max(0.0, dur - min(afo, dur / 2)), min(afo, dur / 2)))
            fl.append('[%d:a]asetpts=PTS-STARTPTS,%s%s,%svolume=%.3f,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=duration=%.3f%s[a%d]'
                      % (i, 'areverse,' if c.get('rev') else '', _vd_atempo(vel), (','.join(ext) + ',') if ext else '', vol, dur, (',' + ','.join(fa)) if fa else '', i))
        else:
            fl.append('anullsrc=r=48000:cl=stereo,atrim=duration=%.3f[a%d]' % (dur, i))
    n_fxin = 0
    for (i_, fxi, fop, fdur) in fx_pend:
        if fxi[1] == 'tela':
            idx = len(clips) + n_fxin
            n_fxin += 1
            args += ['-f', 'lavfi', '-t', '%.3f' % (fdur + 0.2), '-i', fxi[0]]
            fl.append('[vp%d]format=gbrp[vg%d]' % (i_, i_))
            fl.append('[%d:v]setpts=PTS-STARTPTS[fg%d]' % (idx, i_))
            fl.append('[vg%d][fg%d]blend=all_mode=screen:all_opacity=%.2f:shortest=1,format=yuv420p,setsar=1[v%d]' % (i_, i_, fop, i_))
        else:
            fl.append(fxi[2].replace('{V}', 'vp%d' % i_).replace('{O}', 'vq%d' % i_).replace('{n}', str(i_)))
            fl.append('[vq%d]format=yuv420p,setsar=1[v%d]' % (i_, i_))
    n = len(clips)
    gtr = (d.get('trans') or {}).get('tipo') or 'none'
    gdur = float((d.get('trans') or {}).get('dur') or 0.6)

    def juncao(k):
        if clips[k].get('tipo') == 'vazio' or clips[k - 1].get('tipo') == 'vazio':
            return 'none', 0.0
        t = clips[k].get('trans') or {}
        tp = t.get('tipo') or gtr
        du = float(t.get('dur') if t.get('dur') not in (None, '') else gdur)
        if tp not in VD_XF or du < 0.05:
            return 'none', 0.0
        return tp, max(0.05, min(du, 0.45 * min(durs[k - 1], durs[k])))
    js = [None] + [juncao(k) for k in range(1, n)]
    if n == 1:
        vm, am, total = 'v0', 'a0', durs[0]
    elif all(x[0] == 'none' for x in js[1:]):
        fl.append(''.join('[v%d][a%d]' % (i, i) for i in range(n)) + 'concat=n=%d:v=1:a=1[vm][am]' % n)
        vm, am, total = 'vm', 'am', sum(durs)
    else:
        cur, cura, cum = 'v0', 'a0', durs[0]
        for k in range(1, n):
            tp, t = js[k]
            if tp == 'none':
                fl.append('[%s][v%d]concat=n=2:v=1:a=0,fps=%d,settb=1/%d,setsar=1,format=yuv420p[x%d]' % (cur, k, fps, fps, k))
                fl.append('[%s][a%d]concat=n=2:v=0:a=1[ax%d]' % (cura, k, k))
                cum += durs[k]
            else:
                if tp.startswith('x_'):
                    fl.append("[%s][v%d]xfade=transition=custom:expr='%s':duration=%.3f:offset=%.3f[x%d]" % (cur, k, VD_XEXPR[tp[2:]], t, max(0.0, cum - t), k))
                else:
                    fl.append('[%s][v%d]xfade=transition=%s:duration=%.3f:offset=%.3f[x%d]' % (cur, k, tp, t, max(0.0, cum - t), k))
                fl.append('[%s][a%d]acrossfade=d=%.3f[ax%d]' % (cura, k, t, k))
                cum += durs[k] - t
            cur, cura = 'x%d' % k, 'ax%d' % k
        vm, am, total = cur, cura, cum
    alvo = float(d.get('alvo') or 0)
    if alvo > 0.5:
        dif = alvo - total
        if dif > 0.03:
            fl.append('[%s]tpad=stop_mode=clone:stop_duration=%.3f[vt]' % (vm, dif))
            fl.append('[%s]apad=pad_dur=%.3f[at]' % (am, dif))
            vm, am = 'vt', 'at'
        total = alvo
    cadv = []
    if bw != W or bh != H:
        cadv.append('pad=%d:%d:%d:%d:color=%s' % (W, H, px, py, bg))
    cadv.append('format=yuv420p')
    fl.append('[%s]%s[vp]' % (vm, ','.join(cadv)))
    vo = 'vp'
    k = len(clips) + n_fxin
    aud_cam = []
    for j, l in enumerate(d.get('camadas') or []):
        tp = l.get('tipo')
        if tp in ('video', 'foto'):
            arq = l.get('_arq')
        else:
            arq = (s.get('_cpng') or {}).get(str(l.get('id')))
        if not arq:
            continue
        at = max(0.0, float(l.get('at') or 0))
        cx, cy = float(l.get('cx', 50)), float(l.get('cy', 50))
        ch = ['setpts=PTS-STARTPTS']
        adur = 0.0
        if tp == 'video':
            ini, fim = float(l.get('ini') or 0), float(l.get('fim') or 0)
            if fim <= ini:
                fim = ini + 1
            vel = max(0.25, min(4.0, float(l.get('vel') or 1)))
            dur = (fim - ini) / vel
            args += (['-hwaccel', 'auto'] if d.get('_hwdec') else []) + ['-ss', '%.3f' % ini, '-t', '%.3f' % (fim - ini), '-i', arq]
            ch += ['setpts=PTS/%.4f' % vel, 'fps=%d' % fps]
        else:
            dur = max(0.3, float(l.get('dur') or 3))
            args += ['-loop', '1', '-framerate', str(fps), '-t', '%.3f' % dur, '-i', arq]
        if tp in ('video', 'foto'):
            ch.append('scale=%d:-2' % max(16, int(W * max(3.0, min(200.0, float(l.get('wp') or 40))) / 100.0) // 2 * 2))
        ch.append('setsar=1')
        esp = str(l.get('esp') or '')
        if 'h' in esp:
            ch.append('hflip')
        if 'v' in esp:
            ch.append('vflip')
        ch += _vd_efeito_cor(l.get('cor'))
        ch.append('format=rgba')
        chroma = l.get('chroma')
        if chroma and chroma.get('cor'):
            ch.append('chromakey=color=0x%s:similarity=%.3f:blend=0.08' % (_vd_cor(chroma.get('cor'), '00ff00'), 0.02 + 0.48 * max(0.0, min(100.0, float(chroma.get('sim') or 30))) / 100.0))
            ch.append('format=rgba')
        op = max(0.0, min(100.0, float(l.get('op', 100))))
        if op < 99.5:
            ch.append('colorchannelmixer=aa=%.3f' % (op / 100.0))
        rot = float(l.get('rot') or 0)
        if abs(rot) > 0.1 and tp in ('video', 'foto'):
            ra = rot * 3.14159265 / 180.0
            ch.append("rotate=a=%.5f:c=0x00000000:ow='rotw(%.5f)':oh='roth(%.5f)'" % (ra, ra, ra))
        fi_l, fo_l = max(0.0, float(l.get('fi') or 0)), max(0.0, float(l.get('fo') or 0))
        if fi_l > 0.02:
            ch.append('fade=t=in:st=0:d=%.2f:alpha=1' % min(fi_l, dur / 2))
        if fo_l > 0.02:
            ch.append('fade=t=out:st=%.3f:d=%.2f:alpha=1' % (max(0.0, dur - min(fo_l, dur / 2)), min(fo_l, dur / 2)))
        ch.append('setpts=PTS+%.3f/TB' % at)
        fl.append('[%d:v]%s[ly%d]' % (k, ','.join(ch), j))
        if l.get('anim') == 'subir':
            fl.append("[%s][ly%d]overlay=x='%d-w/2':y='%d-h/2+%d*max(0,1-(t-%.3f)/0.8)':eof_action=pass:format=auto:enable='between(t,%.3f,%.3f)',format=yuv420p[ov%d]"
                      % (vo, j, int(W * cx / 100.0), int(H * cy / 100.0), int(H * 0.06), at, at, at + dur, j))
        else:
            fl.append("[%s][ly%d]overlay=x='%d-w/2':y='%d-h/2':eof_action=pass:format=auto:enable='between(t,%.3f,%.3f)',format=yuv420p[ov%d]"
                      % (vo, j, int(W * cx / 100.0), int(H * cy / 100.0), at, at + dur, j))
        vo = 'ov%d' % j
        if tp == 'video' and l.get('audio') and not l.get('mudo'):
            v_ = max(0.0, min(3.0, float(l.get('vol', 1) if l.get('vol') is not None else 1)))
            ext_l = _vd_aext(l)
            fl.append('[%d:a]asetpts=PTS-STARTPTS,%s,%svolume=%.3f,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=duration=%.3f,adelay=%d|%d[lya%d]'
                      % (k, _vd_atempo(vel), (','.join(ext_l) + ',') if ext_l else '', v_, dur, int(at * 1000), int(at * 1000), j))
            aud_cam.append('lya%d' % j)
        k += 1
    if aud_cam:
        fl.append('[%s]%samix=inputs=%d:duration=first:dropout_transition=0:normalize=0[amc]' % (am, ''.join('[%s]' % x for x in aud_cam), 1 + len(aud_cam)))
        am = 'amc'
    if s.get('_overlay'):
        args += ['-loop', '1', '-framerate', str(fps), '-t', '%.3f' % (total + 1), '-i', s['_overlay']]
        a, b = float(d.get('txtIni') or 0), float(d.get('txtFim') or 0)
        en = (":enable='between(t,%.3f,%.3f)'" % (a, b)) if b > a else ''
        fl.append('[%d:v]format=rgba[ovf]' % k)
        fl.append('[vp][ovf]overlay=0:0:format=auto%s,format=yuv420p[vo]' % en)
        vo = 'vo'
        k += 1
    for j, lg in enumerate(s.get('_legs') or []):
        args += ['-loop', '1', '-framerate', str(fps), '-t', '%.3f' % (total + 1), '-i', lg['path']]
        a0, b0 = float(lg['ini']), float(lg['fim'])
        fl.append('[%d:v]format=rgba[lg%d]' % (k, j))
        fl.append("[%s][lg%d]overlay=0:%d:format=auto:enable='between(t,%.3f,%.3f)',format=yuv420p[vl%d]" % (vo, j, int(lg.get('y') or 0), a0, b0, j))
        vo = 'vl%d' % j
        k += 1
    if d.get('fadeIO'):
        f = min(0.6, total / 4)
        fl.append('[%s]fade=t=in:st=0:d=%.2f,fade=t=out:st=%.3f:d=%.2f[vf]' % (vo, f, max(0, total - f), f))
        vo = 'vf'
    ao = am
    entradas_m = []
    entradas_d = []
    for m in (d.get('_trilhas') or []):
        at = max(0.0, float(m.get('at') or 0))
        if at >= total - 0.2:
            continue
        sala = total - at
        por = float(m.get('dur') or 0)
        play = min(sala, por) if por > 0.2 else sala
        td = float(m.get('tdur') or 0)
        if not m.get('loop', True) and td > 0:
            play = min(play, max(0.2, td - float(m.get('ini') or 0)))
        if m.get('loop', True):
            args += ['-stream_loop', '-1']
        args += ['-ss', '%.3f' % max(0.0, float(m.get('ini') or 0)), '-i', m['_arq']]
        fi, fo = max(0.0, float(m.get('fadeIn') or 0)), max(0.0, float(m.get('fadeOut') or 0))
        cm = ['aresample=48000', 'aformat=sample_fmts=fltp:channel_layouts=stereo'] + _vd_aext(m) + ['volume=%.3f' % max(0.0, min(3.0, float(m.get('vol', 0.8))))]
        if fi:
            cm.append('afade=t=in:st=0:d=%.2f' % fi)
        if fo:
            cm.append('afade=t=out:st=%.3f:d=%.2f' % (max(0, play - fo), fo))
        cm.append('atrim=duration=%.3f' % play)
        cm.append('asetpts=PTS-STARTPTS')
        if at > 0.01:
            cm.append('adelay=%d|%d' % (int(at * 1000), int(at * 1000)))
        nm_ = 'mus%d' % (len(entradas_m) + len(entradas_d))
        fl.append('[%d:a]%s[%s]' % (k, ','.join(cm), nm_))
        (entradas_d if m.get('deVideo') else entradas_m).append(nm_)
        k += 1
    if entradas_m and d.get('duck'):
        fl.append('[%s]asplit=2[amA][amB]' % am)
        if len(entradas_m) > 1:
            fl.append('%samix=inputs=%d:duration=longest:dropout_transition=0:normalize=0[mm]' % (''.join('[%s]' % x for x in entradas_m), len(entradas_m)))
            mm = 'mm'
        else:
            mm = entradas_m[0]
        rat = 4 + 16 * max(0.0, min(100.0, float(d.get('duckNivel') if d.get('duckNivel') is not None else 60))) / 100.0
        fl.append('[%s][amB]sidechaincompress=threshold=0.03:ratio=%.1f:attack=40:release=600:makeup=1[mmd]' % (mm, rat))
        fl.append('[amA][mmd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[am2]')
        ao = 'am2'
    elif entradas_m:
        fl.append('[%s]%samix=inputs=%d:duration=first:dropout_transition=0:normalize=0[am2]' % (am, ''.join('[%s]' % x for x in entradas_m), 1 + len(entradas_m)))
        ao = 'am2'
    if entradas_d:
        fl.append('[%s]%samix=inputs=%d:duration=first:dropout_transition=0:normalize=0[am3]' % (ao, ''.join('[%s]' % x for x in entradas_d), 1 + len(entradas_d)))
        ao = 'am3'
    if d.get('fadeIO'):
        f = min(0.6, total / 4)
        fl.append('[%s]afade=t=in:st=0:d=%.2f,afade=t=out:st=%.3f:d=%.2f[af]' % (ao, f, max(0, total - f), f))
        ao = 'af'
    q = d.get('qual') or 'alta'
    crf, preset = {'maxima': (14, 'slow'), 'alta': (18, 'medium'), 'rapida': (23, 'veryfast')}.get(q, (18, 'medium'))
    if d.get('_cod'):
        cod = list(d['_cod'])
    elif d.get('codec') == 'h265':
        cod = ['-c:v', 'libx265', '-crf', str(crf + 4), '-preset', preset if preset != 'slow' else 'medium', '-tag:v', 'hvc1', '-x265-params', 'log-level=error']
    else:
        cod = ['-c:v', 'libx264', '-crf', str(crf), '-preset', preset, '-profile:v', 'high']
    saida = ['-map', '[%s]' % vo, '-map', '[%s]' % ao] + cod + ['-pix_fmt', 'yuv420p', '-r', str(fps), '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
                                                                '-movflags', '+faststart', '-t', '%.3f' % total]
    return args, ';\n'.join(fl), saida, total


def vd_iniciar(d):
    exe = vd_ffmpeg()
    if not exe:
        raise ValueError('O FFmpeg ainda não está instalado. Abra a aba Vídeo e use "Instalar o FFmpeg".')
    base = pasta_do_cliente(d.get('pasta'))
    if not base.is_dir():
        raise ValueError('A pasta do projeto não existe.')
    clips = [dict(c) for c in (d.get('clips') or [])]
    if not clips:
        raise ValueError('O projeto não tem clipes.')
    if len(clips) > 300:
        raise ValueError('Muitos clipes (máximo 300 por vídeo).')
    jid = uuid.uuid4().hex[:10]
    tmp = Path(tempfile.mkdtemp(prefix='vd_'))
    for i, c in enumerate(clips):
        if c.get('tipo') == 'vazio':
            c['_arq'] = ''
            continue
        src = c.get('src') or {}
        f = _vd_arq(src.get('pasta'), src.get('nome'))
        t = vd_tipo(f)
        if c.get('tipo') == 'foto':
            if f.suffix.lower() in EXT_RAW:
                jpg = previa_jpeg(f)
                if not jpg:
                    raise ValueError('Sem prévia dentro do RAW: ' + f.name)
                f = tmp / ('foto%d.jpg' % i)
                f.write_bytes(jpg)
            elif f.suffix.lower() not in EXT_FOTO_VD:
                raise ValueError('Formato de foto não suportado: ' + f.name)
        elif t != 'video':
            raise ValueError('Esse arquivo não é um vídeo: ' + f.name)
        c['_arq'] = str(f)
    d['clips'] = clips
    cams = [dict(l) for l in (d.get('camadas') or [])][:12]
    for i, l in enumerate(cams):
        if l.get('tipo') in ('video', 'foto'):
            src = l.get('src') or {}
            f = _vd_arq(src.get('pasta'), src.get('nome'))
            if l['tipo'] == 'foto':
                if f.suffix.lower() in EXT_RAW:
                    jpg = previa_jpeg(f)
                    if not jpg:
                        raise ValueError('Sem prévia dentro do RAW: ' + f.name)
                    f = tmp / ('cfoto%d.jpg' % i)
                    f.write_bytes(jpg)
                elif f.suffix.lower() not in EXT_FOTO_VD:
                    raise ValueError('Formato de foto não suportado na camada: ' + f.name)
            elif vd_tipo(f) != 'video':
                raise ValueError('A camada não é um vídeo: ' + f.name)
            l['_arq'] = str(f)
    d['camadas'] = cams
    luts = {}
    for c in clips:
        cr = c.get('cor') or {}
        if cr.get('lut') and any(cr['lut'] == x[0] for x in VD_LUTS):
            chave = (cr['lut'], int(cr.get('lutq', 100)))
            if chave not in luts:
                luts[chave] = vd_lut_arquivo(tmp, chave[0], chave[1])
            c['_lutf'] = luts[chave]
    for l in cams:
        cr = l.get('cor') or {}
        if cr.get('lut') and any(cr['lut'] == x[0] for x in VD_LUTS):
            chave = (cr['lut'], int(cr.get('lutq', 100)))
            if chave not in luts:
                luts[chave] = vd_lut_arquivo(tmp, chave[0], chave[1])
            l['cor'] = dict(cr)
    trilhas = []
    for m in list(d.get('trilhas') or []) + ([d['musica']] if d.get('musica') else []):
        if m and (m.get('src') or {}).get('nome'):
            m = dict(m)
            m['_arq'] = str(_vd_arq(m['src'].get('pasta'), m['src'].get('nome')))
            trilhas.append(m)
    if len(trilhas) > 20:
        raise ValueError('Muitas trilhas (máximo 20).')
    d['_trilhas'] = trilhas
    partes = float(d.get('partes') or 0)
    sub = sub_seguro(d.get('sub') or 'Videos')
    pasta_saida = base / sub
    pasta_saida.mkdir(parents=True, exist_ok=True)
    nome = re.sub(r'[^\w\- ]+', '', str(d.get('nome') or 'video'), flags=re.UNICODE).strip().replace(' ', '-').lower()[:60] or 'video'
    saidas = list(d.get('saidas') or [])
    if not saidas:
        raise ValueError('Escolha ao menos um tamanho de saída.')
    for i, s in enumerate(saidas):
        ov = s.get('overlay')
        if ov and ov.startswith('data:image/png;base64,'):
            p = tmp / ('ov%d.png' % i)
            p.write_bytes(base64.b64decode(ov.split(',', 1)[1]))
            s['_overlay'] = str(p)
        s['_cpng'] = {}
        for cid, png in (s.get('camadasPng') or {}).items():
            if isinstance(png, str) and png.startswith('data:image/png;base64,') and len(s['_cpng']) < 40:
                p = tmp / ('cp%d_%s.png' % (i, re.sub(r'\W', '', str(cid))[:20]))
                p.write_bytes(base64.b64decode(png.split(',', 1)[1]))
                s['_cpng'][str(cid)] = str(p)
        s['_legs'] = []
        for j, lg in enumerate((s.get('legs') or [])[:200]):
            png = lg.get('png') or ''
            if png.startswith('data:image/png;base64,') and float(lg.get('fim') or 0) > float(lg.get('ini') or 0):
                p = tmp / ('lg%d_%d.png' % (i, j))
                p.write_bytes(base64.b64decode(png.split(',', 1)[1]))
                s['_legs'].append({'path': str(p), 'ini': float(lg['ini']), 'fim': float(lg['fim']), 'y': int(lg.get('y') or 0)})
    gpu_sel = None
    ac = str(d.get('accel') or 'auto')
    if ac != 'cpu':
        try:
            lista = vd_gpu().get('lista') or []
            gpu_sel = next((g for g in lista if g['id'] == ac), None) or (lista[0] if lista and ac == 'auto' else None)
            if gpu_sel and not vd_cod_gpu(gpu_sel, d.get('codec'), d.get('qual')):
                gpu_sel = None
        except Exception:  # noqa
            gpu_sel = None
    job = {'motor': ('GPU: ' + gpu_sel['nome']) if gpu_sel else 'CPU', 'id': jid, 'estado': 'rodando', 'etapa': 0, 'etapas': len(saidas), 'pct': 0.0, 'arquivos': [], 'erro': '', 'parar': False, 'ini': time.time(), 'atual': '', 'pasta': str(pasta_saida)}
    for k in list(VD_JOBS):
        if len(VD_JOBS) > 4 and VD_JOBS[k]['estado'] != 'rodando':
            del VD_JOBS[k]
    VD_JOBS[jid] = job

    def corre():
        try:
            for ci, c in enumerate(clips):
                if c.get('stab') and c.get('tipo') == 'video' and not job['parar']:
                    job['atual'] = 'Analisando a estabilidade do clipe %d…' % (ci + 1)
                    trf = 'stab%d.trf' % ci
                    try:
                        r_ = subprocess.run([exe, '-hide_banner', '-nostdin', '-v', 'error', '-ss', '%.3f' % float(c.get('ini') or 0), '-t', '%.3f' % max(0.2, float(c.get('fim') or 0) - float(c.get('ini') or 0)),
                                             '-i', c['_arq'], '-vf', 'vidstabdetect=shakiness=6:accuracy=9:result=' + trf, '-f', 'null', '-'],
                                            capture_output=True, text=True, timeout=3600, cwd=str(tmp), **_SEM_JANELA)
                        if r_.returncode == 0 and (tmp / trf).is_file():
                            c['_trf'] = trf
                    except Exception:  # noqa
                        pass
            for i, s in enumerate(saidas):
                if job['parar']:
                    break
                job['etapa'] = i
                dest = pasta_saida / ('%s-%s-%dx%d.mp4' % (nome, re.sub(r'[^\w\-]', '', str(s.get('id') or 'saida')), int(s['w']), int(s['h'])))
                job['atual'] = dest.name
                tentativas = [gpu_sel, None] if gpu_sel and not job.get('gpu_ruim') else [None]
                ok = False
                for tent in tentativas:
                    d['_cod'] = vd_cod_gpu(tent, d.get('codec'), d.get('qual')) if tent else None
                    d['_hwdec'] = bool(tent)
                    job['erro'], job['pct'] = '', 0.0
                    job['motor'] = ('GPU: ' + tent['nome']) if tent else ('CPU' if not gpu_sel else 'CPU (a GPU não conseguiu, usei o processador)')
                    entrada, filtro, saida_args, total = vd_monta(d, s, None, tmp)
                    scr = tmp / ('fc%d.txt' % i)
                    scr.write_text(filtro, encoding='utf-8')
                    log = tmp / ('log%d.txt' % i)
                    ok = False
                    for modo in ('filter_complex_script', '-/filter_complex', 'inline'):
                        opc = {'filter_complex_script': ['-filter_complex_script', str(scr)], '-/filter_complex': ['-/filter_complex', str(scr)],
                               'inline': ['-filter_complex', filtro]}[modo]
                        cmd = [exe, '-hide_banner', '-nostdin', '-v', 'error', '-progress', 'pipe:1', '-nostats'] + (['-filter_complex_threads', '1'] if 'transition=custom' in filtro else []) + entrada + opc + saida_args + ['-y', str(dest) + '.parte.mp4']
                        with open(log, 'w', encoding='utf-8', errors='replace') as lf:
                            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=lf, text=True, cwd=str(tmp), **_SEM_JANELA)
                            job['proc'] = p
                            for ln in p.stdout:
                                if job['parar']:
                                    p.terminate()
                                    break
                                if ln.startswith('out_time_us=') or ln.startswith('out_time_ms='):
                                    try:
                                        seg = int(ln.split('=')[1]) / 1e6
                                        job['pct'] = round(min(0.999, max(0.0, seg / max(total, 0.1))) * 100, 1)
                                    except ValueError:
                                        pass
                            p.wait()
                        txt = log.read_text(encoding='utf-8', errors='replace')
                        if job['parar']:
                            break
                        if p.returncode == 0:
                            ok = True
                            break
                        if 'normalize' in txt and 'amix' in txt and modo == 'filter_complex_script':
                            filtro = filtro.replace(':normalize=0', '')
                            scr.write_text(filtro, encoding='utf-8')
                            continue
                        if not re.search(r'Unrecognized option|Option .* not found|Failed to set value', txt):
                            job['erro'] = (txt.strip().splitlines() or ['falha ao exportar'])[-1][:300]
                            break
                    if ok or job['parar']:
                        if ok and gpu_sel and tent is None:
                            job['gpu_ruim'] = True
                        break
                parte = Path(str(dest) + '.parte.mp4')
                if job['parar']:
                    break
                if not ok:
                    job['erro'] = job['erro'] or 'O FFmpeg não conseguiu montar o vídeo.'
                    break
                if dest.exists():
                    dest.unlink()
                parte.replace(dest)
                job['arquivos'].append(dest.name)
                job['pct'] = 100.0
                if partes >= 1 and total > partes + 0.3:
                    npar = int(math.ceil((total - 0.3) / partes))
                    for q in range(npar):
                        if job['parar']:
                            break
                        dp = dest.with_name('%s-parte%02d.mp4' % (dest.stem, q + 1))
                        job['atual'] = dp.name
                        subprocess.run([exe, '-hide_banner', '-nostdin', '-v', 'error', '-ss', '%.3f' % (q * partes), '-i', str(dest), '-t', '%.3f' % partes,
                                        '-c:v', 'libx264', '-crf', '17', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k',
                                        '-movflags', '+faststart', '-y', str(dp)], capture_output=True, timeout=3600, **_SEM_JANELA)
                        if dp.exists():
                            job['arquivos'].append(dp.name)
            job['estado'] = 'parado' if job['parar'] else ('erro' if job['erro'] else 'pronto')
        except Exception as e:  # noqa
            job['estado'], job['erro'] = 'erro', str(e)
        finally:
            job['seg'] = round(time.time() - job['ini'], 1)
            job.pop('proc', None)
            try:
                for q in pasta_saida.glob('*.parte.mp4'):
                    q.unlink()
                shutil.rmtree(tmp, ignore_errors=True)
            except OSError:
                pass
    threading.Thread(target=corre, daemon=True).start()
    return {'id': jid, 'pasta': str(pasta_saida)}


def vd_status(jid):
    j = VD_JOBS.get(jid)
    if not j:
        raise ValueError('Exportação não encontrada.')
    return {k: v for k, v in j.items() if k not in ('proc', 'parar')}


def vd_parar(jid):
    j = VD_JOBS.get(jid)
    if j:
        j['parar'] = True
        p = j.get('proc')
        try:
            if p:
                p.terminate()
        except Exception:  # noqa
            pass



ST_PROC = {}
ST_CANC = set()


def pasta_downloads() -> Path:
    """Pasta Downloads do usuário (no Windows, a pasta conhecida, mesmo que tenha sido movida)."""
    if sys.platform.startswith('win'):
        try:
            import ctypes
            from ctypes import wintypes
            g = ctypes.c_byte * 16
            guid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID('{374DE290-123F-4565-9164-39C4925E467B}').bytes_le)
            p = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(p)) == 0 and p.value:
                return Path(p.value)
        except Exception:  # noqa
            pass
    d = Path.home() / 'Downloads'
    return d if d.is_dir() else Path.home()


def abrir_no_sistema(caminho: Path):
    if sys.platform.startswith('win'):
        os.startfile(str(caminho))  # noqa
    elif sys.platform == 'darwin':
        subprocess.Popen(['open', str(caminho)])
    else:
        subprocess.Popen(['xdg-open', str(caminho)])


def ler_config():
    try:
        d = json.loads((CONFIG_ARQ if CONFIG_ARQ.exists() else CONFIG_ANTIGO).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def salvar_config(**novo):
    cfg = ler_config()
    cfg.update(novo)
    gravar_atomico(CONFIG_ARQ, json.dumps(cfg, ensure_ascii=False, indent=1).encode("utf-8"))


def contar_dados(p: Path):
    def n(sub, pad):
        d = p / sub
        return len(list(d.glob(pad))) if d.is_dir() else 0
    return n("casamentos", "*.json"), n("arquivos", "*")


def dados_info():
    cas, arq = contar_dados(DADOS)
    return {"pasta": str(DADOS), "padrao": str(DADOS_PADRAO), "casamentos": cas, "arquivos": arq, "aviso": AVISO}


def contar_casamentos(p: Path):
    d = p / "casamentos"
    return len(list(d.glob("*.json"))) if d.is_dir() else 0


def _mais_recente(p: Path):
    try:
        return max((f.stat().st_mtime for f in (p / "casamentos").glob("*.json")), default=0)
    except OSError:
        return 0


def migrar_dados_antigos():
    """Primeira vez com a pasta de dados nova: traz os dados de versões antigas (pasta 'dados' ao lado do programa,
    ou de outra pasta de versão vizinha) e as configurações. Nunca apaga nada da origem."""
    msg = ""
    RAIZ_USUARIO.mkdir(parents=True, exist_ok=True)
    if contar_casamentos(DADOS_PADRAO) == 0:
        cands = [RAIZ_ANTIGA / "dados", BASE / "dados"]
        try:
            for irm in BASE.parent.iterdir():
                if irm.is_dir() and irm != BASE and (irm / "app.py").exists():
                    cands.append(irm / "dados")
        except OSError:
            pass
        cands = [c for c in cands if contar_casamentos(c) > 0]
        if cands:
            origem = max(cands, key=_mais_recente)
            n = 0
            for sub in COLECOES + ("arquivos",):
                if (origem / sub).is_dir():
                    (DADOS_PADRAO / sub).mkdir(parents=True, exist_ok=True)
                    for f in (origem / sub).glob("*"):
                        if f.is_file():
                            shutil.copy2(f, DADOS_PADRAO / sub / f.name)
                            n += 1
            msg = f"Dados trazidos de {origem} ({n} arquivos) para {DADOS_PADRAO}."
            cfg_velho = origem.parent / "config.json"
            if cfg_velho.exists() and not CONFIG_ARQ.exists():
                shutil.copy2(cfg_velho, CONFIG_ARQ)
    if not CONFIG_ARQ.exists() and CONFIG_ANTIGO.exists():
        shutil.copy2(CONFIG_ANTIGO, CONFIG_ARQ)
    ini = BASE / "dados_iniciais" / "pacotes"
    pac = DADOS_PADRAO / "pacotes"
    if ini.is_dir() and not list(pac.glob("*.json")) and contar_casamentos(DADOS_PADRAO) == 0:
        pac.mkdir(parents=True, exist_ok=True)
        for f in ini.glob("*.json"):
            shutil.copy2(f, pac / f.name)
    return msg


def dados_trocar(caminho, acao):
    """acao: verificar | copiar | usar | vazio. Troca a pasta de dados sem precisar reiniciar."""
    global DADOS, AVISO
    novo = pasta_do_cliente(caminho).resolve()
    atual = DADOS.resolve()
    if novo == atual:
        raise ValueError("Essa já é a pasta de dados em uso.")
    try:
        if novo.is_relative_to(atual) or atual.is_relative_to(novo):
            raise ValueError("Escolha uma pasta fora da pasta de dados atual (uma não pode ficar dentro da outra).")
    except AttributeError:  # python < 3.9
        pass
    cas, arq = contar_dados(novo)
    if acao == "verificar":
        return {"existe": novo.exists(), "tem_dados": cas > 0, "casamentos": cas, "arquivos": arq}
    novo.mkdir(parents=True, exist_ok=True)
    teste = novo / ".teste-escrita"
    try:
        teste.write_text("ok")
        teste.unlink()
    except OSError as e:
        raise ValueError("Não consigo gravar nessa pasta: " + str(e))
    copiados = 0
    with TRAVA:
        if acao == "copiar":
            for sub in COLECOES + ("arquivos",):
                origem = atual / sub
                if origem.is_dir():
                    destino = novo / sub
                    destino.mkdir(parents=True, exist_ok=True)
                    for f in origem.glob("*"):
                        if f.is_file():
                            shutil.copy2(f, destino / f.name)
                            copiados += 1
        for sub in COLECOES + ("arquivos",):
            (novo / sub).mkdir(parents=True, exist_ok=True)
        salvar_config(pasta_dados=str(novo))   # só troca depois de tudo dar certo
        DADOS = novo
        AVISO = ""
    try:
        backup_diario()
    except OSError:
        pass
    return {"ok": True, "pasta": str(novo), "copiados": copiados}


# ---------------------------------------------------------------- servidor
class Handler(BaseHTTPRequestHandler):
    server_version = "GestaoCasamentos/1.0"

    def log_message(self, *a):  # silencioso
        pass

    # --- utilidades
    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        return host in ("127.0.0.1", "localhost")

    def _enviar(self, codigo, corpo=b"", tipo="application/json; charset=utf-8", extra=None):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(corpo)

    def _json(self, obj, codigo=200):
        self._enviar(codigo, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _erro(self, codigo, msg):
        self._json({"erro": msg}, codigo)

    def _corpo(self, limite):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limite:
            return None
        return self.rfile.read(n)

    def _protegido(self):
        # só aceita pedidos feitos pela própria página (outros sites não conseguem enviar este cabeçalho)
        return self.headers.get("X-App") == "gestao"

    # --- GET
    def do_GET(self):
        if not self._host_ok():
            return self._erro(403, "acesso negado")
        caminho = urlparse(self.path).path
        if caminho in ("/", "/index.html"):
            return self._arquivo_estatico(BASE / "index.html", "text/html; charset=utf-8")
        if caminho == "/jszip.min.js":
            return self._arquivo_estatico(BASE / "jszip.min.js", "application/javascript; charset=utf-8")
        if caminho.startswith("/_blob/"):
            f = achar_arquivo(unquote(caminho[len("/_blob/"):]))
            if not f:
                return self._erro(404, "arquivo não encontrado")
            tipo = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            return self._enviar(200, f.read_bytes(), tipo)
        if caminho == "/api/pasta-subpastas":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            q = parse_qs(urlparse(self.path).query)
            try:
                base = pasta_do_cliente((q.get("pasta") or [""])[0])
                nomes = sorted(d.name for d in base.iterdir() if d.is_dir() and (d / "dados-do-casamento.json").is_file()) if base.is_dir() else []
                return self._json({"pastas": nomes})
            except ValueError as e:
                return self._erro(400, str(e))
            except OSError as e:
                return self._erro(500, "Não consegui ler a pasta: " + str(e))
        if caminho in ("/api/pasta-ler", "/api/pasta-listar"):
            if not self._protegido():
                return self._erro(403, "acesso negado")
            q = parse_qs(urlparse(self.path).query)
            try:
                base = pasta_do_cliente((q.get("pasta") or [""])[0])
                sub = nome_seguro((q.get("sub") or [""])[0])
                alvo = (base / sub) if sub else base
                if caminho == "/api/pasta-listar":
                    nomes = sorted(f.name for f in alvo.iterdir() if f.is_file() and f.suffix.lower() in EXT_PASTA) if alvo.is_dir() else []
                    return self._json({"arquivos": nomes})
                nome = nome_seguro((q.get("nome") or [""])[0])
                f = alvo / nome
                if not nome or f.suffix.lower() not in EXT_PASTA or not f.is_file():
                    return self._erro(404, "arquivo não encontrado")
                return self._enviar(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")
            except ValueError as e:
                return self._erro(400, str(e))
            except OSError as e:
                return self._erro(500, "Não consegui ler a pasta: " + str(e))
        if caminho == "/api/gestao-id":
            return self._json({"app": "gestao-casamentos-luiz-paulo", "versao": VERSAO})
        if caminho == "/api/atualizacao":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            try:
                return self._json(atualizacao_verificar())
            except ValueError as e:
                return self._erro(502, str(e))
        if caminho == "/api/gpu-info":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            return self._json(info_gpu())
        if caminho == "/api/gpu-bench":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            return self._json(bench_cv())
        if caminho == "/api/ia-status":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            return self._json(ia_status())
        if caminho == "/api/ocr-status":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            return self._json({"ok": OCR["ok"], "motor": OCR["nome"], "erro": OCR["erro"]})
        if caminho == "/api/cv-status":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            return self._json({k: CV[k] for k in ("ok", "instalando", "erro", "versao", "opencl", "usa_opencl")})
        if caminho == "/api/cur-analisa":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            if not CV["ok"]:
                return self._erro(503, "OpenCV não está disponível")
            q = parse_qs(urlparse(self.path).query)
            try:
                base = pasta_do_cliente((q.get("pasta") or [""])[0])
                f = pasta_fotos(base, (q.get("sub") or [""])[0]) / nome_seguro((q.get("nome") or [""])[0])
                if f.suffix.lower() not in (EXT_FOTO | EXT_RAW) or not f.is_file():
                    return self._erro(404, "arquivo não encontrado")
                fl = lambda k: (q.get(k) or ["0"])[0] == "1"
                return self._json(cv_analisa(f, miniatura=fl("thumb"), rosto=fl("face"), so_mini=fl("mini"), gpu=(q.get("gpu") or ["1"])[0] != "0"))
            except ValueError as e:
                return self._erro(422, str(e))
            except Exception as e:  # noqa
                return self._erro(500, "Falha na análise: " + str(e))
        if caminho in ("/api/cur-pessoas-prep", "/api/cur-pessoas"):
            if not self._protegido():
                return self._erro(403, "acesso negado")
            q = parse_qs(urlparse(self.path).query)
            try:
                if caminho.endswith("prep"):
                    erro = pessoas_preparar()
                    return self._json({"ok": not erro, "erro": erro})
                base = pasta_do_cliente((q.get("pasta") or [""])[0])
                f = pasta_fotos(base, (q.get("sub") or [""])[0]) / nome_seguro((q.get("nome") or [""])[0])
                if f.suffix.lower() not in (EXT_FOTO | EXT_RAW) or not f.is_file():
                    return self._erro(404, "arquivo não encontrado")
                return self._json(cv_pessoas(f))
            except ValueError as e:
                return self._erro(422, str(e))
            except Exception as e:  # noqa
                return self._erro(500, "Falha: " + str(e))
        if caminho.startswith("/api/vd-arq/"):
            partes = caminho.split("/")
            f = VD_TOK.get(partes[3]) if len(partes) > 4 else None
            if not f or not os.path.isfile(f):
                return self._erro(404, "arquivo não encontrado")
            return self._enviar_faixa(Path(f))
        if caminho in ("/api/vd-motor", "/api/vd-listar", "/api/vd-info", "/api/vd-thumb", "/api/vd-token", "/api/vd-proxy", "/api/vd-reverso", "/api/vd-gpu", "/api/vd-onda", "/api/vd-silencio", "/api/vd-batidas", "/api/vd-voz", "/api/vd-voz-job", "/api/vd-status", "/api/escolher-midia", "/api/vd-musica-modelo"):
            if not self._protegido():
                return self._erro(403, "acesso negado")
            q = parse_qs(urlparse(self.path).query)
            g = lambda k, d="": (q.get(k) or [d])[0]
            try:
                if caminho == "/api/vd-motor":
                    return self._json(vd_motor())
                if caminho == "/api/vd-musica-modelo":
                    return self._json(vd_musica_modelo(g("id"), g("destino")))
                if caminho == "/api/vd-voz":
                    return self._json(vd_voz_info())
                if caminho == "/api/vd-voz-job":
                    return self._json(vd_voz_status(g("id")))
                if caminho == "/api/vd-gpu":
                    return self._json(vd_gpu(g("again") == "1"))
                if caminho == "/api/vd-status":
                    return self._json(vd_status(g("id")))
                if caminho == "/api/vd-listar":
                    return self._json({"arquivos": vd_listar(g("pasta"))})
                if caminho == "/api/escolher-midia":
                    return self._json(escolher_midia(g("tipo", "midia"), g("inicial")))
                f = _vd_arq(g("pasta"), g("nome"))
                if caminho == "/api/vd-info":
                    return self._json(vd_info(f))
                if caminho == "/api/vd-thumb":
                    return self._enviar(200, vd_thumb(f, float(g("t", "0") or 0), int(g("w", "240") or 240)), "image/jpeg")
                if caminho == "/api/vd-onda":
                    return self._json(vd_onda(f, int(g("pps", "20") or 20)))
                if caminho == "/api/vd-silencio":
                    return self._json(vd_silencio(f, float(g("ini", "0") or 0), float(g("fim", "0") or 0), float(g("db", "-30") or -30), float(g("min", "0.6") or 0.6)))
                if caminho == "/api/vd-batidas":
                    return self._json(vd_batidas(f))
                if caminho == "/api/vd-reverso":
                    return self._json({"url": vd_token(vd_reverso(f, float(g("ini", "0") or 0), float(g("fim", "0") or 0)))})
                if caminho == "/api/vd-proxy":
                    return self._json({"url": vd_token(vd_proxy(f, int(float(g("alt", "540") or 540))))})
                return self._json({"url": vd_token(f)})
            except ValueError as e:
                return self._erro(422, str(e))
            except Exception as e:  # noqa
                return self._erro(500, "Falha: " + str(e))
        if caminho in ("/api/ed-previa", "/api/ed-status"):
            if not self._protegido():
                return self._erro(403, "acesso negado")
            q = parse_qs(urlparse(self.path).query)
            try:
                if caminho == "/api/ed-status":
                    return self._json(ed_status((q.get("id") or [""])[0]))
                if not CV["ok"]:
                    return self._erro(503, "OpenCV não está disponível")
                base = pasta_do_cliente((q.get("pasta") or [""])[0])
                f = pasta_fotos(base, (q.get("sub") or [""])[0]) / nome_seguro((q.get("nome") or [""])[0])
                if f.suffix.lower() not in (EXT_FOTO | EXT_RAW) or not f.is_file():
                    return self._erro(404, "arquivo não encontrado")
                lado = int(max(100, min(3000, int((q.get("lado") or ["1400"])[0]))))
                opc = json.loads((q.get("o") or ["{}"])[0] or "{}")
                dados, info = ed_previa(f, lado, (q.get("orig") or ["0"])[0] == "1", opc)
                from urllib.parse import quote
                return self._enviar(200, dados, "image/jpeg", {"X-Ajuste": quote(info)})
            except ValueError as e:
                return self._erro(422, str(e))
            except Exception as e:  # noqa
                return self._erro(500, "Falha na prévia: " + str(e))
        if caminho in ("/api/cur-listar", "/api/cur-prev"):
            if not self._protegido():
                return self._erro(403, "acesso negado")
            q = parse_qs(urlparse(self.path).query)
            try:
                base = pasta_do_cliente((q.get("pasta") or [""])[0])
                sub = (q.get("sub") or [""])[0]
                if caminho == "/api/cur-listar":
                    return self._json(listar_fotos(base, sub))
                f = pasta_fotos(base, sub) / nome_seguro((q.get("nome") or [""])[0])
                if f.suffix.lower() not in (EXT_FOTO | EXT_RAW) or not f.is_file():
                    return self._erro(404, "arquivo não encontrado")
                prev = previa_jpeg(f)
                if not prev:
                    return self._erro(422, "sem prévia dentro do arquivo")
                ori = exif_basico(f)[0]
                return self._enviar(200, prev, "image/jpeg", {"X-Orientacao": str(ori)})
            except ValueError as e:
                return self._erro(400, str(e))
            except OSError as e:
                return self._erro(500, "Não consegui ler a pasta: " + str(e))
        if caminho == "/api/embutir-log":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            return self._json({"embutir": bool(EMBUTIR_ATIVO), "linhas": list(EMBUTIR_LOG)})
        if caminho == "/api/backup-info":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            return self._json(backup_info())
        if caminho == "/api/exportar":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            nome = "gestao-casamentos-" + time.strftime("%Y-%m-%d-%H%M") + ".zip"
            return self._enviar(200, exportar_tudo(), "application/zip", {"Content-Disposition": f'attachment; filename="{nome}"'})
        if caminho == "/api/capacidades":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            return self._json({"embutir": bool(EMBUTIR_ATIVO)})
        if caminho == "/api/dados-info":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            return self._json(dados_info())
        if caminho == "/api/escolher-fotos":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            try:
                ini = (parse_qs(urlparse(self.path).query).get("inicial") or [""])[0]
                return self._json(escolher_fotos(ini))
            except Exception as e:  # noqa
                return self._erro(500, str(e))
        if caminho == "/api/escolher-pasta":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            try:
                ini = (parse_qs(urlparse(self.path).query).get("inicial") or [""])[0]
                return self._json({"pasta": escolher_pasta(ini)})
            except Exception as e:  # noqa
                return self._erro(500, str(e))
        m = re.match(r"^/api/col/(\w+)(/stamp)?$", caminho)
        if m and m.group(1) in COLECOES:
            if not self._protegido():
                return self._erro(403, "acesso negado")
            if m.group(2):
                return self._json({"stamp": carimbo(m.group(1))})
            return self._json({"docs": listar(m.group(1))})
        self._erro(404, "não encontrado")

    do_HEAD = do_GET

    def _enviar_faixa(self, f: Path):
        """Entrega um arquivo grande (vídeo/áudio) com suporte a Range, para o <video> poder avançar e voltar."""
        try:
            tam = f.stat().st_size
            tipo = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            ini, fim, cod = 0, tam - 1, 200
            m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    ini = int(m.group(1))
                    fim = int(m.group(2)) if m.group(2) else tam - 1
                else:
                    ini = max(0, tam - int(m.group(2)))
                fim = min(fim, tam - 1)
                if ini > fim:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % tam)
                    self.end_headers()
                    return
                cod = 206
            self.send_response(cod)
            self.send_header("Content-Type", tipo)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(fim - ini + 1))
            if cod == 206:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (ini, fim, tam))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command == "HEAD":
                return
            with open(f, "rb") as a:
                a.seek(ini)
                resto = fim - ini + 1
                while resto > 0:
                    b = a.read(min(262144, resto))
                    if not b:
                        break
                    self.wfile.write(b)
                    resto -= len(b)
        except (ConnectionError, OSError):
            pass

    def _arquivo_estatico(self, f: Path, tipo):
        try:
            self._enviar(200, f.read_bytes(), tipo)
        except OSError:
            self._erro(404, "arquivo do programa não encontrado: " + f.name)

    # --- PUT / POST / DELETE
    def do_PUT(self):
        if not (self._host_ok() and self._protegido()):
            return self._erro(403, "acesso negado")
        m = re.match(r"^/api/col/(\w+)/([^/]+)$", urlparse(self.path).path)
        if not m or m.group(1) not in COLECOES:
            return self._erro(404, "não encontrado")
        id_ = unquote(m.group(2))
        if not ID_OK.match(id_):
            return self._erro(400, "id inválido")
        corpo = self._corpo(MAX_JSON)
        if corpo is None:
            return self._erro(413, "documento grande demais")
        try:
            doc = json.loads(corpo.decode("utf-8"))
            if not isinstance(doc, dict):
                raise ValueError
        except ValueError:
            return self._erro(400, "JSON inválido")
        bonito = json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")
        with TRAVA:
            gravar_atomico(pasta(m.group(1)) / (id_ + ".json"), bonito)
        self._json({"ok": True})

    def do_POST(self):
        if not (self._host_ok() and self._protegido()):
            return self._erro(403, "acesso negado")
        rota = urlparse(self.path).path
        if rota == "/api/st-quadro":
            q = parse_qs(urlparse(self.path).query)
            try:
                jid = re.sub(r"[^A-Za-z0-9]", "", (q.get("id") or [""])[0])[:40]
                n = int((q.get("n") or ["0"])[0])
                if not jid or n < 0 or n > 20000:
                    return self._erro(400, "parâmetros inválidos")
                corpo = self._corpo(30 * 1024 * 1024)
                if not corpo:
                    return self._erro(400, "quadro vazio")
                d = Path(tempfile.gettempdir()) / ("gestao_st_" + jid)
                d.mkdir(exist_ok=True)
                rep = int(max(1, min(20000, int((q.get("rep") or ["1"])[0]))))
                for k in range(rep):
                    (d / ("f%05d.jpg" % (n + k))).write_bytes(corpo)
                return self._json({"ok": True})
            except Exception as e:  # noqa
                return self._erro(500, "Falha: " + str(e))
        if rota == "/api/st-fim":
            try:
                dados = json.loads((self._corpo(100000) or b"{}").decode("utf-8"))
                jid = re.sub(r"[^A-Za-z0-9]", "", str(dados.get("id") or ""))[:40]
                fps = int(max(10, min(60, int(dados.get("fps") or 30))))
                d = Path(tempfile.gettempdir()) / ("gestao_st_" + jid)
                exe = vd_ffmpeg()
                if not jid or not d.is_dir():
                    return self._erro(404, "quadros não encontrados")
                if not exe:
                    return self._erro(503, "FFmpeg não encontrado. Instale pela aba Vídeo.")
                out = d / "saida.mp4"
                base_cmd = [exe, "-y", "-framerate", str(fps), "-i", str(d / "f%05d.jpg"), "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
                fim_cmd = ["-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
                accel = str(dados.get("accel") or "auto")
                tentativas = []
                if accel != "cpu":
                    try:
                        for g in vd_gpu().get("lista", []):
                            if accel in ("auto", g["id"]):
                                args = vd_cod_gpu(g, "h264", "alta")
                                if args:
                                    tentativas.append((g["nome"], args))
                                    break
                    except Exception:  # noqa
                        pass
                tentativas.append(("processador", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]))
                r = None
                usado = ""
                for nome_enc, args in tentativas:
                    if jid in ST_CANC:
                        break
                    pr = subprocess.Popen(base_cmd + args + fim_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **_SEM_JANELA)
                    ST_PROC[jid] = pr
                    try:
                        so, se = pr.communicate(timeout=1800)
                    except subprocess.TimeoutExpired:
                        pr.kill()
                        so, se = pr.communicate()
                    finally:
                        ST_PROC.pop(jid, None)
                    r = subprocess.CompletedProcess(pr.args, pr.returncode, so, se)
                    if jid in ST_CANC:
                        break
                    if r.returncode == 0 and out.is_file():
                        usado = nome_enc
                        break
                    out.unlink(missing_ok=True)
                if jid in ST_CANC:
                    ST_CANC.discard(jid)
                    shutil.rmtree(d, ignore_errors=True)
                    return self._erro(409, "cancelado")
                if not usado:
                    return self._erro(500, "FFmpeg falhou: " + (r.stderr.decode("utf-8", "ignore")[-300:] if r else ""))
                dados_mp4 = out.read_bytes()
                shutil.rmtree(d, ignore_errors=True)
                return self._enviar(200, dados_mp4, "video/mp4", {"X-Encoder": usado})
            except Exception as e:  # noqa
                return self._erro(500, "Falha: " + str(e))
        if rota == "/api/st-cancela":
            try:
                dados = json.loads((self._corpo(10000) or b"{}").decode("utf-8"))
                jid = re.sub(r"[^A-Za-z0-9]", "", str(dados.get("id") or ""))[:40]
                if jid:
                    ST_CANC.add(jid)
                    pr = ST_PROC.get(jid)
                    if pr:
                        try:
                            pr.kill()
                        except Exception:  # noqa
                            pass
                    shutil.rmtree(Path(tempfile.gettempdir()) / ("gestao_st_" + jid), ignore_errors=True)
                return self._json({"ok": True})
            except Exception as e:  # noqa
                return self._erro(500, str(e))
        if rota == "/api/st-limpa":
            try:
                dados = json.loads((self._corpo(10000) or b"{}").decode("utf-8"))
                jid = re.sub(r"[^A-Za-z0-9]", "", str(dados.get("id") or ""))[:40]
                if jid:
                    shutil.rmtree(Path(tempfile.gettempdir()) / ("gestao_st_" + jid), ignore_errors=True)
                return self._json({"ok": True})
            except Exception as e:  # noqa
                return self._erro(500, str(e))
        if rota == "/api/salvar":
            q = parse_qs(urlparse(self.path).query)
            try:
                pasta_cli = pasta_do_cliente((q.get("pasta") or [""])[0])
                nome = nome_seguro((q.get("nome") or [""])[0])
                if not nome or Path(nome).suffix.lower() not in EXT_PASTA:
                    return self._erro(400, "tipo de arquivo não permitido")
                corpo = self._corpo(MAX_PASTA)
                if corpo is None:
                    return self._erro(413, "arquivo grande demais")
                sub = nome_seguro((q.get("sub") or [""])[0])
                destino = (pasta_cli / sub / nome) if sub else (pasta_cli / nome)
                with TRAVA:
                    gravar_atomico(destino, corpo)
                return self._json({"ok": True, "caminho": str(destino)})
            except ValueError as e:
                return self._erro(400, str(e))
            except OSError as e:
                return self._erro(500, "Não consegui gravar na pasta: " + str(e))
        if rota in ("/api/ia-instalar", "/api/ia-baixar", "/api/ia-extrair"):
            if not self._protegido():
                return self._erro(403, "acesso negado")
            try:
                dados = json.loads((self._corpo(2000000) or b"{}").decode("utf-8"))
                if rota == "/api/ia-instalar":
                    ia_instalar()
                    return self._json({"ok": True})
                if rota == "/api/ia-baixar":
                    ia_baixar(str(dados.get("modelo") or ""))
                    return self._json({"ok": True})
                return self._json(ia_extrair(str(dados.get("texto") or ""), str(dados.get("modelo") or "")))
            except ValueError as e:
                return self._erro(503, str(e))
            except Exception as e:  # noqa
                return self._erro(500, "Falha na IA: " + str(e)[:200])
        if rota == "/api/ocr":
            if not self._protegido():
                return self._erro(403, "acesso negado")
            try:
                corpo = self._corpo(30000000)
                if not corpo:
                    return self._erro(413, "imagem vazia ou grande demais")
                return self._json({"texto": ocr_texto(corpo), "motor": OCR["nome"]})
            except ValueError as e:
                return self._erro(503, str(e))
            except Exception as e:  # noqa
                return self._erro(500, "Falha na leitura: " + str(e))
        if rota == "/api/cv-instalar":
            cv_instalar_em_segundo_plano(forcar=True)
            return self._json({"ok": True})
        if rota == "/api/cur-exportar":
            try:
                dados = json.loads((self._corpo(5000000) or b"{}").decode("utf-8"))
                with TRAVA:
                    return self._json(exportar_pessoa(dados))
            except ValueError as e:
                return self._erro(422, str(e))
            except Exception as e:  # noqa
                return self._erro(500, "Falha: " + str(e))
        if rota in ("/api/vd-instalar", "/api/vd-exportar", "/api/vd-parar", "/api/vd-voz-instalar", "/api/vd-voz-iniciar", "/api/vd-copiar"):
            try:
                if rota == "/api/vd-instalar":
                    return self._json(vd_instalar())
                if rota == "/api/vd-voz-instalar":
                    return self._json(vd_voz_instalar())
                dados = json.loads((self._corpo(200000000) or b"{}").decode("utf-8"))
                if rota == "/api/vd-parar":
                    vd_parar(dados.get("id"))
                    return self._json({"ok": True})
                if rota == "/api/vd-voz-iniciar":
                    return self._json(vd_voz_iniciar(dados))
                if rota == "/api/vd-copiar":
                    return self._json(vd_copiar(dados))
                return self._json(vd_iniciar(dados))
            except ValueError as e:
                return self._erro(422, str(e))
            except Exception as e:  # noqa
                return self._erro(500, "Falha: " + str(e))
        if rota in ("/api/ed-iniciar", "/api/ed-parar"):
            try:
                dados = json.loads((self._corpo(2000000) or b"{}").decode("utf-8"))
                if rota == "/api/ed-parar":
                    j = ED_JOBS.get(dados.get("id"))
                    if j:
                        j["parar"] = True
                    return self._json({"ok": True})
                return self._json(ed_iniciar(dados))
            except ValueError as e:
                return self._erro(422, str(e))
            except Exception as e:  # noqa
                return self._erro(500, "Falha: " + str(e))
        if rota == "/api/cur-mover":
            try:
                dados = json.loads((self._corpo(5000000) or b"{}").decode("utf-8"))
                with TRAVA:
                    return self._json(mover_selecionadas(dados))
            except ValueError as e:
                return self._erro(400, str(e))
            except Exception as e:  # noqa
                return self._erro(500, "Não consegui mover as fotos: " + str(e))
        if rota == "/api/atualizacao-instalar":
            try:
                return self._json(atualizacao_instalar())
            except (ValueError, zipfile.BadZipFile) as e:
                return self._erro(400, str(e))
            except OSError as e:
                return self._erro(500, "Não consegui atualizar: " + str(e))
        if rota == "/api/reiniciar":
            self._json({"ok": True})
            reiniciar_programa()
            return
        if rota == "/api/dados-pasta":
            try:
                d = json.loads((self._corpo(10000) or b"{}").decode("utf-8"))
                if d.get("acao") not in ("verificar", "copiar", "usar", "vazio"):
                    return self._erro(400, "ação inválida")
                return self._json(dados_trocar(d.get("pasta"), d["acao"]))
            except ValueError as e:
                return self._erro(400, str(e))
            except OSError as e:
                return self._erro(500, "Não consegui usar essa pasta: " + str(e))
        if rota == "/api/backup-config":
            try:
                d = json.loads((self._corpo(10000) or b"{}").decode("utf-8"))
                pasta_extra = str(d.get("pasta") or "").strip()
                if pasta_extra:
                    pe = Path(pasta_extra).expanduser()
                    pe.mkdir(parents=True, exist_ok=True)
                    teste = pe / ".teste-gestao"
                    teste.write_text("ok", encoding="utf-8")
                    teste.unlink()
                salvar_config(backup_extra=pasta_extra)
                backup_diario()
                return self._json(backup_info())
            except OSError as e:
                return self._erro(400, f"Não consegui usar essa pasta: {e}")
        if rota == "/api/backup-agora":
            try:
                backup_diario(forcar=True)
                return self._json(backup_info())
            except OSError as e:
                return self._erro(500, f"Não consegui fazer o backup: {e}")
        if rota == "/api/whatsapp":
            try:
                d = json.loads((self._corpo(10000) or b"{}").decode("utf-8"))
                res = abrir_whatsapp(d.get("url"), {k: d.get(k) for k in ("x", "y", "w", "h")})
                if res.get("estado") == "iniciada" or d.get("acomodar"):
                    tela = d.get("tela") or {}
                    if tela.get("sw"):
                        res["janelas"] = acomodar_janelas(tela, d.get("lado") or "esquerda", d.get("frac") or 0.4)
                return self._json(res)
            except ValueError as e:
                return self._erro(400, str(e))
            except Exception as e:  # noqa
                return self._erro(500, "Não consegui abrir o WhatsApp: " + str(e))
        if rota == "/api/abrir-downloads":
            try:
                abrir_no_sistema(pasta_downloads())
                return self._json({"ok": True})
            except Exception as e:  # noqa
                return self._erro(500, str(e))
        if rota == "/api/abrir-pasta":
            try:
                dados = json.loads((self._corpo(10000) or b"{}").decode("utf-8"))
                pasta_cli = pasta_do_cliente(dados.get("pasta"))
                pasta_cli.mkdir(parents=True, exist_ok=True)
                abrir_no_sistema(pasta_cli)
                return self._json({"ok": True})
            except ValueError as e:
                return self._erro(400, str(e))
            except Exception as e:  # noqa
                return self._erro(500, str(e))
        if rota != "/api/asset":
            return self._erro(404, "não encontrado")
        corpo = self._corpo(MAX_ARQUIVO)
        if corpo is None:
            return self._erro(413, "arquivo grande demais")
        tipo = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        ext = EXT_POR_TIPO.get(tipo, "bin")
        id_ = uuid.uuid4().hex
        with TRAVA:
            gravar_atomico(pasta("arquivos") / f"{id_}.{ext}", corpo)
        self._json({"id": id_, "url": "/_blob/" + id_, "contentType": tipo, "sizeBytes": len(corpo)})

    def do_DELETE(self):
        if not (self._host_ok() and self._protegido()):
            return self._erro(403, "acesso negado")
        caminho = urlparse(self.path).path
        m = re.match(r"^/api/col/(\w+)/([^/]+)$", caminho)
        if m and m.group(1) in COLECOES:
            id_ = unquote(m.group(2))
            if ID_OK.match(id_):
                with TRAVA:
                    f = pasta(m.group(1)) / (id_ + ".json")
                    if f.exists():
                        f.unlink()
            return self._json({"ok": True})
        m = re.match(r"^/api/asset/([^/]+)$", caminho)
        if m:
            f = achar_arquivo(unquote(m.group(1)))
            if f:
                with TRAVA:
                    f.unlink()
            return self._json({"ok": True})
        self._erro(404, "não encontrado")


# ---------------------------------------------------------------- WhatsApp Web (janela própria do Chrome)
PORTA_CDP = 9333        # janela do WhatsApp
PORTA_CDP_APP = 9334    # janela do próprio sistema
WA_URL = "https://web.whatsapp.com/"


def perfil_whatsapp():
    d = Path(os.environ.get("GESTAO_PERFIL_WA") or (Path.home() / ".gestao-casamentos" / "whatsapp-perfil"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def cdp_alvos(porta=None):
    """Lista as janelas de um Chrome controlado por nós (ou None se ele não estiver aberto)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{porta or PORTA_CDP}/json", timeout=1.5) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa
        return None


class _Leitor:
    def __init__(self, sock, inicial=b""):
        self.s, self.b = sock, inicial

    def ler(self, n):
        while len(self.b) < n:
            c = self.s.recv(65536)
            if not c:
                raise ConnectionError("conexão encerrada")
            self.b += c
        out, self.b = self.b[:n], self.b[n:]
        return out


def cdp_chamar(ws_url, metodo, params=None, timeout=6):
    """Envia um comando ao Chrome (protocolo DevTools) usando só a biblioteca padrão."""
    from urllib.parse import urlparse as _up
    u = _up(ws_url)
    s = socket.create_connection((u.hostname, u.port), timeout)
    try:
        chave = base64.b64encode(os.urandom(16)).decode()
        s.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {chave}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        cab = b""
        while b"\r\n\r\n" not in cab:
            c = s.recv(4096)
            if not c:
                raise ConnectionError("sem resposta do Chrome")
            cab += c
        cab, resto = cab.split(b"\r\n\r\n", 1)
        if b" 101 " not in cab.split(b"\r\n")[0]:
            raise RuntimeError("o Chrome recusou a conexão de controle")
        corpo = json.dumps({"id": 1, "method": metodo, "params": params or {}}).encode()
        mask, n = os.urandom(4), len(corpo)
        hdr = bytearray([0x81])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
        s.sendall(bytes(hdr) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(corpo)))
        leitor = _Leitor(s, resto)
        fim = time.time() + timeout
        while time.time() < fim:
            b0, b1 = leitor.ler(2)
            op, ln = b0 & 0x0F, b1 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", leitor.ler(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", leitor.ler(8))[0]
            dados = leitor.ler(ln)
            if op == 8:
                break
            if op == 1:
                msg = json.loads(dados.decode("utf-8"))
                if msg.get("id") == 1:
                    return msg
        return {}
    finally:
        s.close()


def definir_janela(porta, x, y, w, h):
    """Põe a janela do Chrome (da porta indicada) na posição e no tamanho pedidos."""
    pag = None
    for _ in range(12):
        al = cdp_alvos(porta) or []
        pag = next((a for a in al if a.get("type") == "page" and a.get("webSocketDebuggerUrl")), None)
        if pag:
            break
        time.sleep(0.25)
    if not pag:
        return False
    ws = pag["webSocketDebuggerUrl"]
    r = cdp_chamar(ws, "Browser.getWindowForTarget")
    wid = (r.get("result") or {}).get("windowId")
    if wid is None:
        return False
    cdp_chamar(ws, "Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "normal"}})
    cdp_chamar(ws, "Browser.setWindowBounds", {"windowId": wid, "bounds": {"left": int(x), "top": int(y), "width": int(w), "height": int(h)}})
    return True


def acomodar_janelas(geom, lado="esquerda", frac=0.4):
    """WhatsApp de um lado e o sistema do outro, sem uma cobrir a outra."""
    sl, st, sw, sh = (int(geom.get(k) or 0) for k in ("sl", "st", "sw", "sh"))
    if sw < 800 or sh < 400:
        return {"whatsapp": False, "sistema": False}
    try:
        frac = min(0.7, max(0.25, float(frac)))
    except (TypeError, ValueError):
        frac = 0.4
    wa_w = int(sw * frac)
    sis_w = sw - wa_w
    if lado == "direita":
        wa, sis = (sl + sis_w, st, wa_w, sh), (sl, st, sis_w, sh)
    else:
        wa, sis = (sl, st, wa_w, sh), (sl + wa_w, st, sis_w, sh)
    out = {}
    for nome, porta, caixa in (("whatsapp", PORTA_CDP, wa), ("sistema", PORTA_CDP_APP, sis)):
        try:
            out[nome] = definir_janela(porta, *caixa)
        except Exception:  # noqa
            out[nome] = False
    return out


def abrir_whatsapp(url=None, geom=None):
    """Abre (ou reaproveita) a janela do WhatsApp Web, com perfil próprio: o QR code só é lido uma vez."""
    url = url or WA_URL
    if not url.startswith("https://web.whatsapp.com/"):
        raise ValueError("endereço não permitido")
    alvos = cdp_alvos()
    if alvos is not None:
        paginas = [a for a in alvos if a.get("type") == "page"]
        pag = next((a for a in paginas if "whatsapp" in a.get("url", "")), paginas[0] if paginas else None)
        if pag and pag.get("webSocketDebuggerUrl"):
            if url != WA_URL or "whatsapp" not in pag.get("url", ""):
                cdp_chamar(pag["webSocketDebuggerUrl"], "Page.navigate", {"url": url})
            try:
                cdp_chamar(pag["webSocketDebuggerUrl"], "Page.bringToFront")
            except Exception:  # noqa
                pass
            return {"estado": "reaproveitada"}
    exe = os.environ.get("GESTAO_CHROME") or achar_navegador_app()
    if not exe:
        webbrowser.open(url)
        return {"estado": "navegador_padrao"}
    args = [exe, f"--app={url}", f"--user-data-dir={perfil_whatsapp()}", f"--remote-debugging-port={PORTA_CDP}",
            "--no-first-run", "--no-default-browser-check"]
    g = geom or {}
    try:
        if g.get("w") and g.get("h"):
            args.append(f"--window-size={int(g['w'])},{int(g['h'])}")
        if g.get("x") is not None and g.get("y") is not None:
            args.append(f"--window-position={int(g['x'])},{int(g['y'])}")
    except (TypeError, ValueError):
        pass
    args += (os.environ.get("GESTAO_CHROME_EXTRA") or "").split()
    subprocess.Popen(args)
    for _ in range(40):
        time.sleep(0.25)
        if cdp_alvos() is not None:
            break
    return {"estado": "iniciada"}


# ---------------------------------------------------------------- WhatsApp embutido na mesma janela
class _WS:
    """Conexão persistente com o Chrome (protocolo DevTools), só com a biblioteca padrão."""

    def __init__(self, ws_url, timeout=None):
        from urllib.parse import urlparse as _up
        u = _up(ws_url)
        self.s = socket.create_connection((u.hostname, u.port), 8)
        chave = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {chave}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        cab = b""
        while b"\r\n\r\n" not in cab:
            c = self.s.recv(4096)
            if not c:
                raise ConnectionError("sem resposta do Chrome")
            cab += c
        cab, resto = cab.split(b"\r\n\r\n", 1)
        if b" 101 " not in cab.split(b"\r\n")[0]:
            raise RuntimeError("o Chrome recusou a conexão de controle")
        self.l = _Leitor(self.s, resto)
        self.s.settimeout(timeout)
        self.n = 0
        self.trava = threading.Lock()
        self.espera = {}

    def _frame(self, op, corpo):
        with self.trava:
            self._frame_sem_trava(op, corpo)

    def _frame_sem_trava(self, op, corpo):
        mask, n = os.urandom(4), len(corpo)
        hdr = bytearray([0x80 | op])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.s.sendall(bytes(hdr) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(corpo)))

    def enviar(self, metodo, params=None):
        with self.trava:
            self.n += 1
            n = self.n
        self._frame(1, json.dumps({"id": n, "method": metodo, "params": params or {}}).encode())
        return n

    def chamar(self, metodo, params=None, timeout=20):
        """Envia um comando e espera a resposta (a leitura das respostas é feita pelo laço principal)."""
        ev = threading.Event()
        with self.trava:
            self.n += 1
            n = self.n
            self.espera[n] = [ev, None]
        self._frame(1, json.dumps({"id": n, "method": metodo, "params": params or {}}).encode())
        if not ev.wait(timeout):
            self.espera.pop(n, None)
            raise TimeoutError(metodo)
        r = self.espera.pop(n)[1]
        if "error" in r:
            raise RuntimeError(r["error"].get("message", "erro do Chrome"))
        return r.get("result", {})

    def despachar(self, m):
        if "id" in m and m["id"] in self.espera:
            self.espera[m["id"]][1] = m
            self.espera[m["id"]][0].set()

    def ler(self):
        while True:
            b0, b1 = self.l.ler(2)
            op, ln = b0 & 0x0F, b1 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self.l.ler(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self.l.ler(8))[0]
            dados = self.l.ler(ln)
            if op == 8:
                raise ConnectionError("conexão encerrada")
            if op == 9:
                self._frame(10, dados)
                continue
            if op == 1:
                return json.loads(dados.decode("utf-8"))

    def fechar(self):
        try:
            self.s.close()
        except OSError:
            pass


PADRAO_EMBUTIR = os.environ.get("GESTAO_EMBUTIR_PADRAO") or "https://web.whatsapp.com/*"
EMBUTIR_ATIVO = False
EMBUTIR_LOG = collections.deque(maxlen=120)


def _log(msg):
    EMBUTIR_LOG.append(time.strftime("%H:%M:%S ") + str(msg)[:600])


def _sem_bloqueio_de_frame(cabecalhos):
    """Remove X-Frame-Options e frame-ancestors, só para a página do WhatsApp aparecer no painel."""
    out = []
    for h in cabecalhos or []:
        nome = h.get("name", "").lower()
        if nome == "x-frame-options":
            continue
        if nome in ("content-security-policy", "content-security-policy-report-only"):
            val = re.sub(r"(?i)\s*frame-ancestors[^;]*;?", "", h.get("value", "")).strip().strip(";").strip()
            if not val:
                continue
            out.append({"name": h["name"], "value": val})
            continue
        out.append(h)
    return out


_SALTA = {"content-length", "transfer-encoding", "content-encoding", "connection", "keep-alive"}


def _atender_pedido(ws, p, frame_principal=None):
    """O Chrome faz a abertura de quadro NORMAL (o WhatsApp só aceita assim). Aqui só trocamos os cabeçalhos da resposta."""
    rid = p["requestId"]
    try:
        url = p["request"]["url"]
        status = p.get("responseStatusCode")
        if status is None:
            # pedido ainda não saiu: faz parecer a abertura de uma página normal (o WhatsApp recusa pedidos "de quadro")
            hs = {k: v for k, v in (p["request"].get("headers") or {}).items()
                  if not k.lower().startswith("sec-fetch-") and k.lower() not in ("referer", "upgrade-insecure-requests")}
            antes = {k: v for k, v in (p["request"].get("headers") or {}).items() if k.lower().startswith("sec-fetch-")}
            hs.update({"Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none",
                       "Sec-Fetch-User": "?1", "Upgrade-Insecure-Requests": "1"})
            _log(f"pedido: {url} | antes {antes or 'sem Sec-Fetch-*'} | agora como abertura de página")
            ws.enviar("Fetch.continueRequest", {"requestId": rid, "headers": [{"name": k, "value": v} for k, v in hs.items()]})
            return
        _log(f"resposta recebida: {url} status={status} (quadro {str(p.get('frameId'))[:8]})")
        cab_orig = p.get("responseHeaders") or []
        bloqueadores = [h["name"] for h in cab_orig if h.get("name", "").lower() in ("x-frame-options",)
                        or (h.get("name", "").lower().startswith("content-security-policy") and "frame-ancestors" in h.get("value", "").lower())]
        _log(f"cabeçalhos de bloqueio de quadro: {bloqueadores or 'nenhum'}")
        if 300 <= int(status) < 400:
            ws.enviar("Fetch.continueResponse", {"requestId": rid})
            return
        r = ws.chamar("Fetch.getResponseBody", {"requestId": rid})
        corpo = base64.b64decode(r["body"]) if r.get("base64Encoded") else r.get("body", "").encode("utf-8")
        _log(f"corpo original: {len(corpo)} bytes; início: {corpo[:100]!r}")
        cabs = _sem_bloqueio_de_frame([h for h in cab_orig if h.get("name", "").lower() not in _SALTA])
        ws.enviar("Fetch.fulfillRequest", {"requestId": rid, "responseCode": int(status), "responseHeaders": cabs,
                                           "body": base64.b64encode(corpo).decode()})
        _log(f"ENTREGUE ao painel: status {status}, {len(corpo)} bytes")
    except Exception as e:  # noqa
        _log(f"ERRO ao preparar a página do WhatsApp: {type(e).__name__}: {e}")
        _log(traceback.format_exc().strip().splitlines()[-1])
        try:
            ws.enviar("Fetch.continueResponse", {"requestId": rid})
        except Exception:  # noqa
            pass


def _sessao_embutir():
    global EMBUTIR_ATIVO
    al = cdp_alvos(PORTA_CDP_APP)
    pag = next((a for a in (al or []) if a.get("type") == "page" and a.get("webSocketDebuggerUrl")
                and (a.get("url") or "").startswith("http://127.0.0.1:")), None)
    if not pag:
        raise RuntimeError("janela do sistema não encontrada")
    ws = _WS(pag["webSocketDebuggerUrl"])
    try:
        ws.enviar("Page.enable")
        ws.enviar("Fetch.enable", {"patterns": [{"urlPattern": PADRAO_EMBUTIR, "resourceType": "Document", "requestStage": "Request"},
            {"urlPattern": PADRAO_EMBUTIR, "resourceType": "Document", "requestStage": "Response"}]})
        EMBUTIR_ATIVO = True
        _log("controle do painel ligado")
        frame_principal = {"v": None}
        # id do quadro principal (usado quando o quadro do WhatsApp ainda não existe para o Chrome)
        def _descobrir():
            try:
                frame_principal["v"] = ws.chamar("Page.getFrameTree", timeout=8)["frameTree"]["frame"]["id"]
            except Exception:  # noqa
                pass
        threading.Thread(target=_descobrir, daemon=True).start()
        while True:
            m = ws.ler()
            ws.despachar(m)
            if m.get("method") == "Fetch.requestPaused":
                threading.Thread(target=_atender_pedido, args=(ws, m["params"], frame_principal["v"]), daemon=True).start()
    finally:
        if EMBUTIR_ATIVO:
            _log("controle do painel desligado")
        EMBUTIR_ATIVO = False
        ws.fechar()


def iniciar_embutir():
    def laco():
        while True:
            try:
                _sessao_embutir()
            except Exception:  # noqa
                pass
            time.sleep(1.5)
    threading.Thread(target=laco, daemon=True).start()


# ---------------------------------------------------------------- janela
def achar_navegador_app():
    """Procura Chrome ou Edge para abrir como janela de aplicativo (sem barra de endereço)."""
    candidatos = []
    if sys.platform.startswith("win"):
        for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            raiz = os.environ.get(var)
            if raiz:
                candidatos += [
                    Path(raiz) / "Google/Chrome/Application/chrome.exe",
                    Path(raiz) / "Microsoft/Edge/Application/msedge.exe",
                ]
    elif sys.platform == "darwin":
        candidatos += [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ]
    else:
        for nome in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
            achado = shutil.which(nome)
            if achado:
                candidatos.append(Path(achado))
    for c in candidatos:
        if c.exists():
            return str(c)
    return None


def maximizar_janela(porta):
    """Garante que a janela do sistema fique maximizada (o Chrome às vezes lembra o tamanho antigo)."""
    try:
        pag = None
        for _ in range(40):
            al = cdp_alvos(porta) or []
            pag = next((a for a in al if a.get("type") == "page" and a.get("webSocketDebuggerUrl")), None)
            if pag:
                break
            time.sleep(0.25)
        if not pag:
            return
        ws = pag["webSocketDebuggerUrl"]
        wid = (cdp_chamar(ws, "Browser.getWindowForTarget").get("result") or {}).get("windowId")
        if wid is not None:
            cdp_chamar(ws, "Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "maximized"}})
    except Exception:  # noqa
        pass


def abrir_janela(url):
    exe = achar_navegador_app()
    if exe:
        try:
            perfil = Path(tempfile.gettempdir()) / "gestao-casamentos-perfil"
            subprocess.Popen([exe, f"--app={url}", "--start-maximized",
                              f"--user-data-dir={perfil}", f"--remote-debugging-port={PORTA_CDP_APP}", "--no-first-run"])
            threading.Thread(target=maximizar_janela, args=(PORTA_CDP_APP,), daemon=True).start()
            return
        except OSError:
            pass
    webbrowser.open(url)


def porta_em_uso(porta):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", porta)) == 0


def _versao_tupla(v):
    out = []
    for p in re.findall(r"\d+", str(v or ""))[:4]:
        out.append(int(p))
    return tuple(out + [0] * (4 - len(out)))


def _gh_get(url, binario=False, limite=80 * 1024 * 1024):
    req = urllib.request.Request(url, headers={"User-Agent": "GestaoCasamentos/" + VERSAO, "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=25) as r:
        dados = r.read(limite + 1)
    if len(dados) > limite:
        raise ValueError("Arquivo grande demais.")
    return dados if binario else dados.decode("utf-8", "replace")


def atualizacao_verificar():
    """Procura versão nova no GitHub: pasta atualizacao/ do repositório e, se não achar, o último Release."""
    achado = None
    try:
        m = json.loads(_gh_get(GITHUB_RAW + "versao.json?t=" + str(int(time.time()))))
        if m.get("version") and m.get("file"):
            achado = {"ultima": str(m["version"]), "notas": str(m.get("notes") or "").strip(),
                      "url": GITHUB_RAW + urllib.request.quote(str(m["file"]))}
    except Exception:  # noqa
        pass
    try:
        r = json.loads(_gh_get(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"))
        v = re.sub(r"^[^\d]*", "", str(r.get("tag_name") or r.get("name") or ""))
        zips = [a for a in (r.get("assets") or []) if str(a.get("name", "")).lower().endswith(".zip")]
        a = next((x for x in zips if "atualiza" in x["name"].lower()), zips[0] if zips else None)
        if v and a and (not achado or _versao_tupla(v) > _versao_tupla(achado["ultima"])):
            achado = {"ultima": v, "notas": str(r.get("body") or "").strip(), "url": a["browser_download_url"]}
    except Exception:  # noqa
        pass
    if not achado:
        raise ValueError("Não consegui verificar no GitHub. Confira a internet e tente de novo.")
    achado["atual"] = VERSAO
    achado["tem"] = _versao_tupla(achado["ultima"]) > _versao_tupla(VERSAO)
    return achado


_PROTEGIDOS = {"dados", "config.json", "__pycache__", "_antes_da_atualizacao"}


def atualizacao_instalar():
    info = atualizacao_verificar()
    if not info["tem"]:
        return {"ok": True, "versao": VERSAO, "mensagem": "Você já está na versão mais nova."}
    bruto = _gh_get(info["url"], binario=True)
    tmp = Path(tempfile.mkdtemp(prefix="gestao-atualiza-"))
    try:
        zf = zipfile.ZipFile(io.BytesIO(bruto))
        nomes = [n for n in zf.namelist() if not n.endswith("/")]
        for n in nomes:
            if n.startswith("/") or ".." in Path(n).parts:
                raise ValueError("Pacote de atualização inválido.")
        raiz = "programa/"
        if raiz + "app.py" not in nomes or raiz + "index.html" not in nomes:
            raise ValueError("Pacote de atualização incompleto (faltam app.py ou index.html).")
        for n in nomes:
            if not n.startswith(raiz):
                continue
            rel = Path(n[len(raiz):])
            if not rel.parts or rel.parts[0] in _PROTEGIDOS or rel.parts[0] in COLECOES:
                continue
            alvo = tmp / "novo" / rel
            alvo.parent.mkdir(parents=True, exist_ok=True)
            alvo.write_bytes(zf.read(n))
        import py_compile
        py_compile.compile(str(tmp / "novo" / "app.py"), cfile=str(tmp / "app.pyc"), doraise=True)
        # guarda a versão atual (só para o caso de algo dar errado) e troca os arquivos
        ant = BASE / "_antes_da_atualizacao"
        shutil.rmtree(ant, ignore_errors=True)
        ant.mkdir(exist_ok=True)
        feitos = []
        try:
            for f in sorted((tmp / "novo").rglob("*")):
                if not f.is_file():
                    continue
                rel = f.relative_to(tmp / "novo")
                destino = BASE / rel
                if destino.exists():
                    (ant / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(destino, ant / rel)
                destino.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, destino)
                feitos.append(rel)
        except OSError:
            for rel in feitos:  # desfaz o que já tinha trocado
                if (ant / rel).exists():
                    shutil.copy2(ant / rel, BASE / rel)
            raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"ok": True, "versao": info["ultima"], "mensagem": "Atualizado para a versão " + info["ultima"] + ". Reiniciando…"}


def reiniciar_programa():
    """Liga o programa de novo (sem abrir outra janela) e encerra este processo."""
    cmd = [sys.executable, str(BASE / "app.py"), "--sem-janela"] + [a for a in sys.argv[1:] if a != "--sem-janela"]
    codigo = ("import subprocess,time,sys\n"
              "time.sleep(2)\n"
              "fl=0x10 if sys.platform=='win32' else 0\n"
              "subprocess.Popen(%r,cwd=%r,creationflags=fl)\n" % (cmd, str(BASE)))
    subprocess.Popen([sys.executable, "-c", codigo], cwd=str(BASE))
    threading.Timer(0.7, lambda: os._exit(0)).start()


def porta_e_nossa(porta):
    """True só se quem responde nessa porta é este programa (e não outro sistema do usuário)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{porta}/api/gestao-id", timeout=1.5) as r:
            return json.loads(r.read().decode("utf-8", "replace")).get("app") == "gestao-casamentos-luiz-paulo"
    except Exception:  # noqa
        return False


def main():
    global DADOS, AVISO
    ap = argparse.ArgumentParser(description="Gestão de Casamentos · Luiz Paulo Fotografia")
    ap.add_argument("--pasta", help="pasta onde ficam os dados (padrão: dados ao lado deste arquivo)")
    ap.add_argument("--porta", type=int, default=8765)
    ap.add_argument("--sem-janela", action="store_true", help="não abre a janela automaticamente")
    args = ap.parse_args()

    try:
        aviso_mig = migrar_dados_antigos() if not (args.pasta or os.environ.get("GESTAO_DADOS")) else ""
    except OSError as e:
        aviso_mig = ""
        print(" Aviso: não consegui trazer os dados antigos:", e)
    if aviso_mig:
        print(" " + aviso_mig)
    cfg_pd = str(ler_config().get("pasta_dados") or "")
    if cfg_pd and Path(cfg_pd).expanduser().resolve() in ((RAIZ_ANTIGA / "dados").resolve(), RAIZ_ANTIGA.resolve()):
        cfg_pd = ""   # era só o padrão antigo: agora o padrão é a pasta do programa
    escolhida = args.pasta or os.environ.get("GESTAO_DADOS") or cfg_pd or str(DADOS_PADRAO)
    DADOS = Path(escolhida).expanduser().resolve()
    try:
        DADOS.mkdir(parents=True, exist_ok=True)
    except OSError:
        AVISO = f"A pasta de dados configurada ({DADOS}) não está disponível (o Google Drive está aberto?). Usando a pasta padrão por enquanto."
        print(" AVISO:", AVISO)
        DADOS = DADOS_PADRAO.resolve()
        DADOS.mkdir(parents=True, exist_ok=True)
    url = f"http://127.0.0.1:{args.porta}/"

    if porta_em_uso(args.porta):
        if porta_e_nossa(args.porta):
            print("O sistema já está aberto. Abrindo a janela…")
            if not args.sem_janela:
                abrir_janela(url)
            return
        # a porta está ocupada por OUTRO programa: procura uma livre (e vê se o sistema já está aberto em alguma)
        livre = None
        for p in range(args.porta + 1, args.porta + 40):
            if not porta_em_uso(p):
                livre = p
                break
            if porta_e_nossa(p):
                print("O sistema já está aberto. Abrindo a janela…")
                if not args.sem_janela:
                    abrir_janela(f"http://127.0.0.1:{p}/")
                return
        if livre is None:
            print(" Nao encontrei uma porta livre. Feche outros programas ou use: python app.py --porta 9000")
            return
        print(f" A porta {args.porta} já é usada por outro programa. Usando a porta {livre}.")
        args.porta = livre
        url = f"http://127.0.0.1:{args.porta}/"

    for sub in COLECOES + ("arquivos",):
        pasta(sub)
    try:
        backup_diario()
    except OSError as e:
        print("Aviso: não consegui fazer o backup do dia:", e)

    iniciar_backups()
    ocr_garantir_instalado()
    ia_garantir_instalado()
    if not _cv_carregar():
        cv_instalar_em_segundo_plano()
    else:
        print(" OpenCV %s ativo%s." % (CV['versao'], ' (GPU via OpenCL)' if CV['usa_opencl'] else ' (CPU)'))
    rawpy_instalar_em_segundo_plano()
    servidor = ThreadingHTTPServer(("127.0.0.1", args.porta), Handler)
    print("=" * 60)
    print(" Gestão de Casamentos · Luiz Paulo Fotografia")
    print(f" Endereço : {url}")
    print(f" Programa : {BASE}")
    print(f" Dados    : {DADOS}")
    print(" Mantenha esta janela aberta enquanto usa o sistema.")
    print(" Para encerrar, feche esta janela (ou aperte Ctrl+C).")
    print("=" * 60)
    if os.environ.get("GESTAO_EMBUTIR") == "1":  # experimental; o WhatsApp recusa pedidos vindos de quadro
        iniciar_embutir()
    if not args.sem_janela:
        threading.Timer(0.6, abrir_janela, args=(url,)).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrado.")
    finally:
        servidor.server_close()
        try:   # se foi o programa que ligou o Ollama, desliga junto (libera a memória)
            if IA.get('proc') and IA['proc'].poll() is None:
                IA['proc'].terminate()
        except Exception:  # noqa
            pass


if __name__ == "__main__":
    main()
