#!/usr/bin/env python3
"""Delegação em cascata: o agente pago (Claude, Antigravity...) só orquestra e
confere; modelos grátis (Nemotron e outros) fazem e revisam o trabalho.

Comandos:
  verificar        checa hardware, Ollama e chaves, e recomenda modelos
  estimar          calcula se compensa delegar uma tarefa
  executar         roda subtarefas em cascata (faz -> revisa trocando de modelo)
  listar-modelos   mostra os modelos configurados e quais estão disponíveis

Só usa a biblioteca padrão do Python 3.9+.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CONFIG_PADRAO = RAIZ / "config" / "modelos.json"
CONFIG_EXEMPLO = RAIZ / "config" / "modelos.example.json"

PROVEDORES = {
    "ollama": {"base": "http://localhost:11434/v1", "chave": None, "por_minuto": 0},
    "nvidia": {"base": "https://integrate.api.nvidia.com/v1", "chave": "NVIDIA_API_KEY", "por_minuto": 40},
    "openrouter": {"base": "https://openrouter.ai/api/v1", "chave": "OPENROUTER_API_KEY", "por_minuto": 20},
}

# ---------------------------------------------------------------- hardware

def _ram_gb() -> float:
    sistema = platform.system()
    try:
        if sistema == "Linux":
            for linha in Path("/proc/meminfo").read_text().splitlines():
                if linha.startswith("MemTotal:"):
                    return int(linha.split()[1]) / 1024 / 1024
        if sistema == "Darwin":
            saida = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=10)
            return int(saida.stdout.strip()) / 1024 ** 3
        if sistema == "Windows":
            import ctypes

            class MEM(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MEM()
            m.dwLength = ctypes.sizeof(MEM)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / 1024 ** 3
    except Exception:
        pass
    return 0.0


def _vram_gb() -> float:
    if not shutil.which("nvidia-smi"):
        return 0.0
    try:
        saida = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, timeout=10)
        return max((int(x) for x in saida.stdout.split() if x.strip().isdigit()), default=0) / 1024
    except Exception:
        return 0.0


def memoria_util(ram_gb: float, vram_gb: float, apple_silicon: bool) -> float:
    """Memória que um modelo local pode usar com folga."""
    return ram_gb * 0.75 if apple_silicon else max(vram_gb, ram_gb * 0.5)


def recomendar_local(ram_gb: float, vram_gb: float, apple_silicon: bool) -> str | None:
    """Escolhe o maior Nemotron local que cabe com folga na memória."""
    memoria = memoria_util(ram_gb, vram_gb, apple_silicon)
    if memoria >= 24:
        return "nemotron-3-nano:30b"
    if memoria >= 6:
        return "nemotron-3-nano:4b"
    return None


EXTENSOES_CODIGO = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".kt", ".c", ".cc", ".cpp", ".h",
                    ".cs", ".go", ".rs", ".rb", ".php", ".swift", ".gd", ".lua", ".dart", ".sql",
                    ".html", ".css", ".vue", ".svelte", ".sh"}
EXTENSOES_TEXTO = {".md", ".txt", ".docx", ".rst", ".tex", ".odt", ".csv"}
IGNORAR = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".godot"}


def tipo_do_projeto(pasta: Path, limite: int = 5000) -> str:
    """'codigo' ou 'texto', contando as extensões dos arquivos do projeto."""
    codigo = texto = vistos = 0
    for raiz, dirs, arquivos in os.walk(pasta):
        dirs[:] = [d for d in dirs if d not in IGNORAR]
        for nome in arquivos:
            ext = Path(nome).suffix.lower()
            codigo += ext in EXTENSOES_CODIGO
            texto += ext in EXTENSOES_TEXTO
            vistos += 1
            if vistos >= limite:
                break
        if vistos >= limite:
            break
    return "texto" if texto > codigo else "codigo"


def recomendar_modelos(ram_gb: float, vram_gb: float, apple_silicon: bool, tipo: str) -> list[str]:
    """Dois modelos locais de famílias diferentes, para a revisão cruzada.

    Nemotron faz o raciocínio geral; o segundo depende do projeto:
    Qwen2.5-Coder para código, Gemma 3 para texto.
    """
    memoria = memoria_util(ram_gb, vram_gb, apple_silicon)
    modelos = []
    nemotron = recomendar_local(ram_gb, vram_gb, apple_silicon)
    if nemotron:
        modelos.append(nemotron)
    if tipo == "codigo":
        for minimo, nome in ((14, "qwen2.5-coder:14b"), (6, "qwen2.5-coder:7b"), (3, "qwen2.5-coder:3b"),
                             (1.5, "qwen2.5-coder:1.5b")):
            if memoria >= minimo:
                modelos.append(nome)
                break
    else:
        for minimo, nome in ((12, "gemma3:12b"), (5, "gemma3:4b"), (1.5, "gemma3:1b")):
            if memoria >= minimo:
                modelos.append(nome)
                break
    return modelos


def verificar(args) -> int:
    ram, vram = _ram_gb(), _vram_gb()
    apple = platform.system() == "Darwin" and platform.machine() == "arm64"
    tipo = args.tipo or tipo_do_projeto(Path(args.projeto))
    locais = recomendar_modelos(ram, vram, apple, tipo)
    ollama = shutil.which("ollama")
    rel = {
        "sistema": f"{platform.system()} {platform.machine()}",
        "ram_gb": round(ram, 1),
        "vram_gb": round(vram, 1),
        "apple_silicon": apple,
        "ollama_instalado": bool(ollama),
        "ollama_rodando": _ollama_rodando(),
        "chaves": {p: bool(os.environ.get(c["chave"])) for p, c in PROVEDORES.items() if c["chave"]},
        "tipo_do_projeto": tipo,
        "modelos_locais_recomendados": locais,
    }
    passos = []
    if locais:
        if not ollama:
            passos.append("Instalar o Ollama: https://ollama.com/download")
        for nome in locais:
            passos.append(f"Baixar o modelo local: ollama pull {nome}")
        if len(locais) < 2:
            passos.append("Só um modelo local cabe: usar um modelo na nuvem como revisor.")
    else:
        passos.append("Pouca memória para modelo local: usar só modelos na nuvem.")
    if not rel["chaves"].get("nvidia"):
        passos.append("Criar a chave grátis da NVIDIA em https://build.nvidia.com/settings/api-keys "
                      "e salvar na variável NVIDIA_API_KEY")
    if not rel["chaves"].get("openrouter"):
        passos.append("(Opcional) Criar a chave do OpenRouter em https://openrouter.ai/keys e salvar em "
                      "OPENROUTER_API_KEY, para ter outros modelos grátis na revisão")
    if not CONFIG_PADRAO.exists():
        passos.append("Copiar config/modelos.example.json para config/modelos.json e ajustar")
    rel["proximos_passos"] = passos
    print(json.dumps(rel, ensure_ascii=False, indent=2))
    return 0


def _ollama_rodando() -> bool:
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=2):
            return True
    except Exception:
        return False

# ---------------------------------------------------------------- estimativa

def estimar_custo(tokens_entrada: int, tokens_saida: int, subtarefas: int = 1,
                  peso_saida: float = 5.0, tokens_brief: int = 400,
                  fracao_resultado: float = 0.35, tokens_teste: int = 1500) -> dict:
    """Compara o custo em tokens do agente pago fazendo sozinho x delegando.

    Saída custa ~5x a entrada nos modelos pagos, por isso o peso.
    Delegando, o agente pago escreve um brief por subtarefa (saída), lê o
    resultado final (entrada, só a fração que ele precisa conferir) e roda
    os testes.
    """
    direto = tokens_entrada + tokens_saida * peso_saida
    delegado = (subtarefas * tokens_brief * peso_saida
                + tokens_saida * fracao_resultado
                + tokens_teste)
    economia = 1 - delegado / direto if direto else 0.0
    return {
        "custo_direto": round(direto),
        "custo_delegado": round(delegado),
        "economia": round(economia, 2),
        "compensa": economia >= 0.4,
    }


def estimar(args) -> int:
    entrada = args.tokens_entrada
    for caminho in args.arquivo or []:
        entrada += Path(caminho).stat().st_size // 4  # ~4 caracteres por token
    r = estimar_custo(entrada, args.tokens_saida, args.subtarefas)
    r["tokens_entrada"] = entrada
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r["compensa"] else 3

# ---------------------------------------------------------------- modelos

def carregar_config(caminho: Path | None = None) -> dict:
    caminho = caminho or (CONFIG_PADRAO if CONFIG_PADRAO.exists() else CONFIG_EXEMPLO)
    return json.loads(Path(caminho).read_text(encoding="utf-8"))


class Limitador:
    """Respeita o limite de pedidos por minuto de cada provedor."""

    def __init__(self):
        self._ultimo: dict[str, float] = {}
        self._trava = threading.Lock()

    def esperar(self, provedor: str):
        por_minuto = PROVEDORES.get(provedor, {}).get("por_minuto", 0)
        if not por_minuto:
            return
        intervalo = 60 / por_minuto
        with self._trava:
            agora = time.monotonic()
            pronto = self._ultimo.get(provedor, 0) + intervalo
            espera = max(0.0, pronto - agora)
            self._ultimo[provedor] = agora + espera
        if espera:
            time.sleep(espera)


LIMITADOR = Limitador()


def chamar_modelo(modelo: dict, mensagens: list[dict], tentativas: int = 3) -> str:
    prov = PROVEDORES[modelo["provedor"]]
    cabecalhos = {"Content-Type": "application/json"}
    if prov["chave"]:
        chave = os.environ.get(prov["chave"])
        if not chave:
            raise RuntimeError(f"Falta a variável {prov['chave']}")
        cabecalhos["Authorization"] = f"Bearer {chave}"
    corpo = json.dumps({"model": modelo["id"], "messages": mensagens,
                        "temperature": modelo.get("temperatura", 0.2),
                        "max_tokens": modelo.get("max_tokens", 4096)}).encode()
    for tentativa in range(tentativas):
        LIMITADOR.esperar(modelo["provedor"])
        pedido = urllib.request.Request(prov["base"] + "/chat/completions", corpo, cabecalhos)
        try:
            with urllib.request.urlopen(pedido, timeout=modelo.get("timeout", 300)) as resp:
                dados = json.load(resp)
            return dados["choices"][0]["message"]["content"] or ""
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and tentativa < tentativas - 1:
                time.sleep(5 * (tentativa + 1))
                continue
            raise
    raise RuntimeError("sem resposta")

# ---------------------------------------------------------------- cascata

PROMPT_FAZER = ("Você é um executor. Faça a tarefa abaixo por completo e responda só com o "
                "resultado final, sem explicações.\n\nTAREFA:\n{tarefa}")
PROMPT_REVISAR = ("Você é um revisor rigoroso. Outro modelo fez a tarefa abaixo. Procure erros, "
                  "partes faltando e problemas de qualidade.\n"
                  "Se estiver correto e completo, responda só: APROVADO\n"
                  "Senão, responda só com a versão corrigida completa.\n\n"
                  "TAREFA:\n{tarefa}\n\nRESULTADO ATUAL:\n{resultado}")


def ordem_de_modelos(modelos: list[dict], inicio: int, rodadas: int) -> list[dict]:
    """Executor + revisores, sempre trocando de modelo entre rodadas."""
    n = len(modelos)
    return [modelos[(inicio + i) % n] for i in range(rodadas + 1)]


def cascata(tarefa: str, modelos: list[dict], inicio: int, rodadas: int, chamar=chamar_modelo) -> dict:
    ordem = ordem_de_modelos(modelos, inicio, rodadas)
    historico = []
    resultado = chamar(ordem[0], [{"role": "user", "content": PROMPT_FAZER.format(tarefa=tarefa)}])
    historico.append({"etapa": "fazer", "modelo": ordem[0]["id"]})
    aprovado = False
    for revisor in ordem[1:]:
        resposta = chamar(revisor, [{"role": "user",
                                     "content": PROMPT_REVISAR.format(tarefa=tarefa, resultado=resultado)}])
        if resposta.strip().upper().startswith("APROVADO"):
            historico.append({"etapa": "revisar", "modelo": revisor["id"], "mudou": False})
            aprovado = True
            break
        resultado = resposta
        historico.append({"etapa": "revisar", "modelo": revisor["id"], "mudou": True})
    return {"resultado": resultado, "aprovado_pelo_ultimo_revisor": aprovado, "historico": historico}


def executar(args) -> int:
    cfg = carregar_config(Path(args.config) if args.config else None)
    modelos = [m for m in cfg["modelos"] if m.get("ativo", True)]
    if args.so_local:
        modelos = [m for m in modelos if m["provedor"] == "ollama"]
    if len(modelos) < 2:
        print("Configure pelo menos 2 modelos ativos para a revisão cruzada.", file=sys.stderr)
        return 2
    subtarefas = json.loads(Path(args.subtarefas).read_text(encoding="utf-8"))
    rodadas = max(1, min(args.rodadas, 3))
    saida = {}
    with cf.ThreadPoolExecutor(max_workers=args.paralelo) as pool:
        futuros = {pool.submit(cascata, st["tarefa"], modelos, i, rodadas): st.get("id", str(i))
                   for i, st in enumerate(subtarefas)}
        for fut in cf.as_completed(futuros):
            ident = futuros[fut]
            try:
                saida[ident] = fut.result()
            except Exception as e:  # uma subtarefa com erro não derruba as outras
                saida[ident] = {"erro": str(e)}
    Path(args.saida).write_text(json.dumps(saida, ensure_ascii=False, indent=2), encoding="utf-8")
    erros = sum(1 for v in saida.values() if "erro" in v)
    print(f"{len(saida) - erros} subtarefas prontas, {erros} com erro. Resultado em {args.saida}")
    return 1 if erros else 0


def modelos_remotos(provedor: str) -> list[str]:
    prov = PROVEDORES[provedor]
    cab = {}
    if prov["chave"] and os.environ.get(prov["chave"]):
        cab["Authorization"] = f"Bearer {os.environ[prov['chave']]}"
    with urllib.request.urlopen(urllib.request.Request(prov["base"] + "/models", headers=cab), timeout=30) as r:
        return sorted(m["id"] for m in json.load(r).get("data", []))


def listar_modelos(args) -> int:
    if args.remoto:
        for ident in modelos_remotos(args.remoto):
            if not args.filtro or args.filtro.lower() in ident.lower():
                print(ident)
        return 0
    cfg = carregar_config(Path(args.config) if args.config else None)
    for m in cfg["modelos"]:
        prov = PROVEDORES[m["provedor"]]
        pronto = (_ollama_rodando() if m["provedor"] == "ollama"
                  else bool(os.environ.get(prov["chave"])))
        estado = "pronto" if pronto else "falta configurar"
        print(f"{'ativo ' if m.get('ativo', True) else 'inativo'}  {m['provedor']:10} {m['id']:45} {estado}")
    return 0

# ---------------------------------------------------------------- CLI

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="comando", required=True)
    v = sub.add_parser("verificar")
    v.add_argument("--projeto", default=".", help="pasta do projeto, para saber se é código ou texto")
    v.add_argument("--tipo", choices=["codigo", "texto"], help="força o tipo do projeto")
    v.set_defaults(func=verificar)

    e = sub.add_parser("estimar")
    e.add_argument("--tokens-entrada", type=int, default=0, help="tokens que a tarefa precisa ler")
    e.add_argument("--tokens-saida", type=int, required=True, help="tokens que a tarefa vai gerar")
    e.add_argument("--subtarefas", type=int, default=1)
    e.add_argument("--arquivo", action="append", help="arquivo que a tarefa lê (soma na entrada)")
    e.set_defaults(func=estimar)

    x = sub.add_parser("executar")
    x.add_argument("subtarefas", help='JSON: [{"id": "...", "tarefa": "..."}]')
    x.add_argument("--saida", default="resultado-cascata.json")
    x.add_argument("--rodadas", type=int, default=2, help="rodadas de revisão (1 a 3)")
    x.add_argument("--paralelo", type=int, default=4)
    x.add_argument("--so-local", action="store_true", help="usar só modelos do Ollama (nada sai do PC)")
    x.add_argument("--config")
    x.set_defaults(func=executar)

    l = sub.add_parser("listar-modelos")
    l.add_argument("--config")
    l.add_argument("--remoto", choices=sorted(PROVEDORES), help="lista os modelos que o provedor oferece agora")
    l.add_argument("--filtro", help="ex.: nemotron, free")
    l.set_defaults(func=listar_modelos)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
