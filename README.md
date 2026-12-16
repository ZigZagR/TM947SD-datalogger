# TM947SD Datalogger v2

Monitor local para um ou mais termômetros Lutron TM947SD. Cada aparelho usa uma porta serial própria e fornece até quatro canais simultâneos. O programa exibe as leituras, classifica as temperaturas por ingrediente e grava históricos diários em CSV e Excel.

## Instalação no Windows

Use Python 3.9 ou superior com Tkinter. No PowerShell, na pasta do projeto, execute

```powershell
python -m pip install -r requirements.txt
python tm947sd_logger.py run --simulate --devices 2 --gui
```

Se o Windows oferecer apenas o inicializador `py`, substitua `python` por `py` nos comandos. O simulador funciona sem adaptadores e mantém seus dados em `logs/simulacao/`.

## Primeira conexão

1. Ligue cada TM947SD a um adaptador serial compatível com a saída P2 do equipamento.
2. Execute `python tm947sd_logger.py ports`. Identifique os adaptadores pela descrição. Uma porta COM também pode pertencer a outro dispositivo, como Bluetooth.
3. Abra `python tm947sd_logger.py run --gui`. Clique em **+ Adicionar**, escolha a porta, informe um nome e salve. Repita para os demais termômetros.
4. Confirme que as leituras correspondem ao visor de cada aparelho antes de iniciar o uso normal. Selecione um ingrediente em cada canal que precisar de classificação.

Use **Editar** para mudar o nome ou a porta, desativar ou remover um cadastro. A remoção preserva o histórico. **Ampliar** exibe um aparelho em grade 2×2 sem interromper os demais. F11 alterna a tela cheia e Esc volta à janela. Ao fechar a janela ou pressionar Ctrl+C no terminal, aguarde a última exportação.

### Uso pelo terminal

```powershell
python tm947sd_logger.py run --port COM3 --port COM4 --gui
python tm947sd_logger.py run --port COM3
python tm947sd_logger.py run --gui --fullscreen
python tm947sd_logger.py run --help
```

As portas acima são exemplos. Cada `--port` cadastra ou reativa a porta e restringe a sessão aos aparelhos indicados. Ao iniciar sem `--port`, o programa inclui todos os cadastros ativos. Omita `--gui` para acompanhar pelo terminal.

O arquivo local `config.json` guarda nome, porta, estado ativo e identificador. O contador `next_id` evita reutilizar o histórico de aparelhos removidos. Ao trocar um adaptador, edite o cadastro para manter o identificador. Não troque fisicamente os equipamentos entre portas sem atualizar o cadastro. Veja o formato em [config.example.json](config.example.json). Use `--config` para indicar outro caminho.

| Opção | Padrão | Efeito |
| --- | --- | --- |
| `--log-interval` | 10 s | Intervalo entre amostras CSV |
| `--xlsx-every` | 60 s | Intervalo entre exportações Excel |
| `--stale` | 10 s | Tempo máximo de validade de um canal sem novo quadro |
| `--duration` | 0 | Duração em segundos. Zero mantém o monitor ligado |
| `--outdir` | logs | Pasta de registros |
| `--ingredients` | ingredientes.xlsx | Catálogo compartilhado pela janela |

Os três intervalos ficam salvos quando informados em modo real. Use **Editar** para dar nomes aos canais. Os nomes e os ingredientes selecionados ficam salvos por aparelho em `config.json`. O terminal também registra os ingredientes salvos. A simulação não lê nem altera o cadastro real. Uma segunda instância não pode gravar na mesma pasta.

## Painel de processo e alarmes

Cada canal mostra até cinco minutos de leituras. A faixa sombreada indica o intervalo ideal e uma interrupção da linha indica ausência de leitura. A tendência compara os últimos dez segundos, considerando estável uma variação inferior a 0,5 °C ou 0,9 °F. O cronômetro de tempo ideal contínuo volta a zero ao sair da faixa ou perder a leitura. A máxima e o gráfico reiniciam ao mudar o ingrediente ou iniciar um lote.

Com a janela aberta, o alerta soa ao entrar em **Muito quente** ou **Queimado** e se repete a cada dez segundos. **Silenciar** interrompe o som dos alertas atuais, mantendo o aviso visual. Uma nova faixa de alarme ou outro canal em alerta volta a tocar, mesmo quando você amplia um aparelho diferente. O som depende das configurações do Windows. Confira a audibilidade no local de operação. Não há alarme sonoro no modo terminal, sem leitura ou sem ingrediente válido.

## Lotes e histórico

1. Selecione um ingrediente e aguarde uma temperatura válida. Clique em **Iniciar lote** e digite o código da produção.
2. O ingrediente e seus limites ficam fixos nesse canal até o fim do lote. Outros canais podem acompanhar lotes independentes.
3. Clique em **Finalizar** e confirme. O arquivo `logs/tm01/lotes.csv` do primeiro aparelho, por exemplo, registra início, encerramento, duração, tempo ideal acumulado e máxima. A unidade do resumo é a do ingrediente. Os horários dos eventos permitem consultar as leituras do período.
4. Use **Histórico** para alternar entre leituras e lotes, escolher o arquivo e buscar por texto. A lista mostra primeiro os registros mais recentes, em páginas de 100 linhas. **Atualizar** inclui novas gravações.

O fechamento normal com lotes abertos registra uma interrupção após confirmação. Se houver queda de energia ou encerramento forçado, o evento de início pode ficar sem encerramento. Lotes não são retomados automaticamente.

## Ingredientes

Se ainda não tiver catálogo, copie `exemplo.xlsx` para `ingredientes.xlsx` e preencha a aba **Ingredientes**. Para criar um catálogo com exemplos, execute `python tm947sd_logger.py init-ingredients`. Na primeira abertura gráfica, o programa cria esse catálogo se o arquivo padrão estiver ausente. O comando de criação preserva arquivos existentes.

Preencha **Ingrediente**, **Min** e **Max**. As colunas opcionais são **Tipo**, **Ambiente_Max**, **Atencao**, **Queimado**, **Unidade** e **Observacoes**. Revise os limites antes do uso. Quando faltam limites de atenção e de queimado, o programa calcula cada próximo limite somando metade da amplitude ideal, com incremento mínimo de cinco graus. A classificação converte °C e °F conforme a unidade do ingrediente.

| Cor | Condição |
| --- | --- |
| Cinza | Sem dados, sem ingrediente ou até o limite ambiente configurado abaixo de Min |
| Azul | Abaixo de Min e acima do limite ambiente |
| Verde | De Min a Max, inclusive |
| Amarelo | Acima de Max até Atencao |
| Vermelho | Acima de Atencao e abaixo de Queimado |
| Preto | A partir de Queimado |

Salve a planilha e clique em **Recarregar ingredientes**. Em caso de falha de leitura, a janela mantém o último catálogo válido.

## Históricos e recuperação

Cada aparelho grava em sua pasta, por exemplo `logs/tm01/tm947sd_2026-12-16.csv`. Os arquivos anteriores permanecem onde estavam. O CSV registra horário local, T1 a T4, unidade e ingredientes. Uma sonda aberta ou uma leitura expirada fica em branco. Sem nenhum valor válido no aparelho, o programa pula a amostra. O primeiro registro ocorre após um intervalo completo.

O Excel inclui gráfico em **Log** e estatísticas por canal em **Summary**. Feche o arquivo se o Excel bloquear a atualização. O CSV continua sendo gravado e a exportação será repetida no próximo ciclo. Para reconstruir um relatório de seis ou dez colunas, use o caminho do CSV desejado. O comando substitui o XLSX correspondente.

```powershell
python tm947sd_logger.py export logs/tm01/tm947sd_2026-12-16.csv
```

Consulte `logs/app.log` para diagnóstico. O arquivo gira ao atingir aproximadamente 2 MB e mantém três cópias. Evite executar duas instâncias gravando na mesma pasta.

## Diagnóstico e testes

A comunicação usa 9600 baud, 8N1 e quadros de 16 bytes com início 0x02 e fim 0x0D. O leitor descarta ruído, invalida a sonda ao receber o quadro aberto e tenta reabrir a porta a cada três segundos após falha. Uma porta aberta sem quadros válidos aparece como **Sem dados**.

Libere a porta antes de usar `capture`. A captura gera arquivos BIN e TXT com os bytes recebidos. DTR fica ativo por padrão e RTS inativo. Use `--no-dtr` e `--rts` conforme o adaptador.

```powershell
python tm947sd_logger.py capture --port COM3 --seconds 20
python tm947sd_logger.py run --simulate --devices 4 --gui --sim-faults
python tm947sd_logger.py run --simulate --sim-channels 1,3 --duration 30
python -m unittest discover -s tests -v
python -m tests.soak
```

Com `--sim-faults`, o primeiro simulador retira a sonda T1 entre 4 e 7 segundos, desconecta aos 10 segundos e reinicia o ciclo após a reconexão. Os outros continuam normalmente.

O ensaio `tests.soak` dura oito horas, exige computador ativo e acompanha 16 canais, fila de exportação e gravação. O arquivo `logs/simulacao/estabilidade/<data-hora>/status.log` registra o progresso e o resultado **APROVADO** ou **REPROVADO**. Para uma verificação curta use `python -m tests.soak --seconds 75`.

Para validar com dois aparelhos físicos, compare T1 de cada um com o respectivo visor, retire uma sonda, desconecte um adaptador e reconecte na mesma porta. Confira a continuidade do segundo histórico, a recuperação do primeiro e a liberação das portas ao fechar o programa.
