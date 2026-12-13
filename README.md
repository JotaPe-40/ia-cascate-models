# Delegação em cascata

Uma skill para Claude Code, Antigravity e outros agentes: o agente pago divide a tarefa, modelos grátis fazem e revisam o trabalho uns dos outros, e o agente pago só confere o final com testes. A ideia é gastar o mínimo possível de tokens pagos.

```
tarefa grande
   └─ agente pago divide e estima o que compensa delegar
        ├─ subtarefa 1 → modelo A faz → modelo B revisa → modelo C revisa
        ├─ subtarefa 2 → modelo B faz → modelo C revisa → modelo A revisa
        └─ ...
   └─ agente pago aplica e roda os testes
```

Cada família de modelo erra de um jeito diferente, por isso o revisor é sempre outro modelo.

## Começando

```bash
git clone https://github.com/JotaPe-40/ia-cascate-models
cd ia-cascate-models
python scripts/cascata.py verificar --projeto ../seu-projeto
```

Depois, peça ao seu agente: **"use a skill delegacao-em-cascata para configurar"**. Ele lê o resultado da verificação, pergunta o que precisa e mostra o passo a passo (instalar o Ollama, baixar os modelos, criar a chave grátis da NVIDIA). Se tudo já estiver configurado, ele vai direto para a divisão das tarefas.

Para usar como skill, copie esta pasta para a pasta de skills do seu agente (no Claude Code, `~/.claude/skills/delegacao-em-cascata`).

## Comandos

| Comando | O que faz |
|---|---|
| `verificar` | Checa memória, placa de vídeo, Ollama e chaves, vê se o projeto é de código ou texto e sugere os modelos locais |
| `estimar` | Calcula se compensa delegar (sai com código 3 quando não compensa) |
| `executar` | Roda as subtarefas em paralelo, em cascata, e grava o resultado em JSON |
| `listar-modelos` | Mostra os modelos configurados, ou com `--remoto nvidia` os que o provedor oferece |

## Provedores

| Provedor | Custo | Chave |
|---|---|---|
| Ollama (local) | grátis, usa o seu computador | nenhuma |
| NVIDIA (build.nvidia.com) | grátis com limite | `NVIDIA_API_KEY` |
| OpenRouter (modelos `:free`) | grátis, 20/min e 50/dia sem créditos | `OPENROUTER_API_KEY` |

Planos grátis na nuvem podem guardar os pedidos. Para código privado, use `--so-local`.

## Modelos sugeridos

| Projeto | Modelos locais (o maior que couber) |
|---|---|
| Código | Nemotron 3 Nano (4b ou 30b) + Qwen2.5-Coder (1.5b a 14b) |
| Texto | Nemotron 3 Nano (4b ou 30b) + Gemma 3 (1b a 12b) |

## Testes

```bash
python -m unittest discover -s tests
```

Só usa a biblioteca padrão do Python 3.9 ou mais novo.

## Licença

MIT. Veja o arquivo LICENSE.
