---
name: delegacao-em-cascata
description: Divide uma tarefa grande em subtarefas e delega a modelos grátis (Nemotron da NVIDIA e outros, locais pelo Ollama ou na nuvem), que fazem e revisam o trabalho uns dos outros em cascata. O agente pago (Claude, Antigravity) só orquestra e confere no final com testes, para gastar o mínimo de tokens. Use quando o usuário pedir para delegar, economizar tokens, usar o Nemotron ou modelos grátis, ou rodar o comando inicial desta skill.
---

# Delegação em cascata

Você é o orquestrador. Os modelos grátis fazem o trabalho pesado; você divide, decide o que compensa delegar e confere o resultado final.

## 1. Comando inicial (primeira vez num computador)

1. Rode `python scripts/cascata.py verificar --projeto <pasta do projeto>` e leia o JSON. Ele detecta se o projeto é de código ou de texto; se errar, use `--tipo codigo` ou `--tipo texto`.
2. Mostre ao usuário, em poucas linhas: memória, placa de vídeo, se o Ollama está instalado, quais chaves existem e os modelos locais recomendados (um Nemotron e um de outra família que combina com o projeto: Qwen2.5-Coder para código, Gemma 3 para texto, no maior tamanho que cabe na memória). Pergunte se ele quer seguir essa sugestão ou trocar.
3. Pergunte antes de seguir:
   - se ele quer usar modelos locais (nada sai do computador), na nuvem, ou os dois;
   - se o código do projeto pode ir para provedores na nuvem (os planos grátis podem guardar ou usar os pedidos; código privado ou com segredos deve ficar só no local).
4. Dê o passo a passo de `proximos_passos`, um passo por vez, e espere ele confirmar cada um. Nunca peça para ele colar uma chave de API no chat: ela vai numa variável de ambiente ou num arquivo `.env` que não entra no git.
5. Monte `config/modelos.json` a partir do exemplo com os modelos escolhidos (pelo menos 2 ativos, de famílias diferentes). Confira os ids com `python scripts/cascata.py listar-modelos --remoto nvidia --filtro nemotron` e `listar-modelos`.

## 2. Usando num projeto

Se `config/modelos.json` já existe e `listar-modelos` mostra pelo menos 2 modelos prontos, pule o passo 1 e comece aqui.

1. **Entenda a tarefa** e quais arquivos ela precisa ler.
2. **Divida** em subtarefas independentes, cada uma com tudo que o modelo precisa saber (ele não vê o projeto): objetivo, trechos de código relevantes, formato da resposta e critério de pronto.
3. **Estime** cada subtarefa ou o conjunto:
   `python scripts/cascata.py estimar --tokens-saida N --arquivo caminho [--subtarefas K]`
   Saída 0 = compensa; saída 3 = não compensa, faça você mesmo. Regra geral: delegar compensa quando a tarefa gera muito texto ou lê arquivos grandes; em tarefas pequenas, escrever o pedido e ler a resposta custa quase o mesmo que fazer.
4. **Delegue** o que compensa: escreva `subtarefas.json` (`[{"id": "...", "tarefa": "..."}]`) e rode
   `python scripts/cascata.py executar subtarefas.json --rodadas 2` (use `--so-local` se o código não pode sair do computador).
   Cada subtarefa vai para um modelo; depois outro modelo revisa, trocando de modelo a cada rodada, até alguém aprovar ou acabarem as rodadas (máximo 3; mais que isso quase não melhora).
5. **Confira barato**: aplique os resultados e rode os testes automáticos do projeto. Leia só o que falhar. Se não houver testes, escreva os testes primeiro (pode delegar isso também) — sem conferência automática, erros parecidos podem passar por todos os revisores.
6. Refaça só as subtarefas que falharam, mandando o erro do teste junto.

## Regras

- Nunca mande senhas, chaves, `.env` ou dados pessoais para os modelos.
- Respeite os limites grátis: o OpenRouter grátis aceita 20 pedidos por minuto e 50 por dia sem créditos; o script já espaça os pedidos.
- Diga ao usuário quanto foi delegado e o que ainda precisou ser feito por você.
