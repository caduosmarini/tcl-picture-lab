# TCL Picture Lab 0.4.1

Integração experimental e independente para consultar e ajustar uma TV TCL pelo Home Assistant (HA). Usa a entidade da integração oficial [Android Debug Bridge](https://www.home-assistant.io/integrations/androidtv/) já configurada no HA. As consultas e os comandos são locais.

![Ícone do TCL Picture Lab](custom_components/tcl_picture_lab/brand/icon.png)

> **Ao atualizar da série 0.2**, revise a autorização nas opções. A mesma permissão passa a incluir som, troca de HDMI e sincronização HDMI-CEC. Novas instalações começam em modo de leitura. O brilho automático em SDR tem um interruptor próprio.

## Instalação e atualização

É preciso ter uma TV TCL com ADB autorizado, uma entidade `media_player` da integração Android Debug Bridge e Home Assistant **2026.10.0 ou posterior**. A [resposta síncrona de `androidtv.adb_command`](https://github.com/home-assistant/core/blob/2026.10.0/homeassistant/components/androidtv/services.py) permite verificar as leituras da TV. Uma entidade Google Cast não oferece esse recurso.

Use o **repositório personalizado** `https://github.com/caduosmarini/tcl-picture-lab`. A instalação por URL independe da [inclusão no catálogo padrão](https://www.hacs.xyz/docs/publish/include/).

- **HA 2026.11 ou posterior** — Em **Configurações > Marketplace**, conecte o GitHub se solicitado. Escolha **Adicionar por link**, cole a URL e instale TCL Picture Lab. Veja a [documentação do Marketplace](https://www.home-assistant.io/integrations/marketplace/).
- **HA 2026.10 com HACS** — No menu de três pontos do HACS, abra **Repositórios personalizados**, cole a URL, selecione **Integração** e adicione o repositório. Abra TCL Picture Lab e escolha **Download**. Consulte o [guia do HACS](https://www.hacs.xyz/docs/faq/custom_repositories/).

1. Reinicie o HA quando solicitado. Em **Configurações > Dispositivos e serviços > Adicionar integração**, procure TCL Picture Lab.
2. Selecione a entidade ADB da TV. Com a tela ligada, aguarde o primeiro ciclo e confira **Diagnóstico**, **Entrada ativa** e as leituras de imagem.
3. Nas opções, mantenha o mapa de entradas em `{}` para detecção automática. Se tiver um sensor confiável de formato de vídeo, selecione-o. Habilite **Permitir ajustes** somente se quiser enviar comandos à TV.

Para atualizar, baixe a nova versão no mesmo gerenciador e reinicie o HA quando solicitado. Para remover, exclua primeiro a entrada da integração em **Dispositivos e serviços** e depois o download. Perfis salvos podem permanecer no armazenamento local do HA. Na instalação manual, copie `custom_components/tcl_picture_lab` para `custom_components` da configuração do HA e reinicie.

## O que está disponível

As entidades ficam agrupadas em um dispositivo TCL Picture Lab. A integração agenda leituras a cada 60 segundos. A disponibilidade depende da entrada, do firmware e dos dados que a TV confirma.

**A versão 0.4.0 elimina a navegação por menus.** O componente envia comandos locais e verifica o resultado na TV. Os sete botões que abriam janelas, inclusive o atalho de modo somente áudio, são retirados do dispositivo ao atualizar. Revise automações e cartões que usavam esses botões. Nenhum aplicativo adicional é necessário na TV.

### Imagem

| Ajuste | Com autorização de escrita |
|---|---|
| Iluminação do painel | Controle de 0 a 100. Corresponde a *Brightness* no menu TCL. |
| Contraste | Controle de 0 a 100. |
| Contraste dinâmico | Desligado, baixo ou alto. |
| Espaço de cor | Automático, nativo, personalizado ou 3D LUT. |
| Filtro de luz azul | Interruptor experimental com releitura. Pode limitar os ajustes de temperatura de cor no menu. |
| Modo de imagem | Seletor experimental para HDMI identificada, com opções da família do modo atual. |
| Nível de preto, matiz, saturação e temperatura de cor | Somente leitura. |

Na G08 com Android 14 e firmware `V8-T653T01-LF1V632`, o seletor de modo envia o ajuste pelo serviço de imagem da TCL. Exige uma HDMI confirmada e em primeiro plano no painel físico. A seleção direta foi verificada na família **Dolby Visão IQ (51)**, **Filme brilhante (46)** e **Filme escuro (47)**. Um sensor que informe um sinal incompatível bloqueia a seleção. O componente mantém os demais modos somente para consulta até que haja validação.

Desde a versão 0.4.1, o seletor também fica indisponível quando a leitura periódica detecta uma janela sobre a HDMI. Volte à reprodução e aguarde a próxima leitura. A integração verifica novamente a entrada, o foco e o modo na própria TV antes de enviar o comando. A mudança de modo pode alterar os demais valores de imagem, por isso a integração relê todos esses valores.

O nível de preto é um ajuste separado da iluminação do painel. Nitidez, gama, escurecimento local, mapeamento de tons HDR, interpolação de movimento e VRR continuam sem controle direto.

### Fontes e HDMI-CEC

- **Fonte ativa** — Seis sensores binários identificam HDMI 1 a 4, TV ao vivo e aplicativos. Com a fonte e o modo confirmados, somente um fica ligado. Se a identificação falhar, todos ficam indisponíveis.
- **Estado de cada porta** — Sensores separados mostram o que o Android informa sobre cada HDMI. Uma conexão pode estar em espera ou com estado indeterminado.
- **Entrada HDMI** — O seletor solicita a troca para uma porta reconhecida e confere a entrada resultante. Um mapa personalizado precisa incluir o identificador físico da porta para permitir a troca.
- **Sincronização HDMI-CEC** — Com CEC habilitado, dois interruptores permitem ligar a TV quando um equipamento inicia a reprodução e colocar os equipamentos em espera junto com a TV. Há indicadores de disponibilidade, ativação, controle de volume, áudio do sistema e conexão ARC/eARC. A ativação geral do CEC continua a cargo da TV.

### Áudio

O seletor **Saída de áudio** alterna entre **Alto-falantes da TV** e **ARC/eARC**. O sensor **Saída de áudio ativa** verifica a rota de mídia do Android. Uma conexão eARC pode existir sem que o áudio esteja saindo por ela. Se o Android indicar Bluetooth, várias rotas ou uma saída desconhecida, o seletor fica indisponível.

Na mesma versão da G08, a seleção direta altera somente a preferência TCL `tcl_device_out_type` entre saída interna (2) e ARC/eARC (16). A preferência e a saída efetiva de mídia precisam coincidir antes e depois da troca. O modo automático, uma rota ambígua ou um firmware sem validação impedem a mudança. Uma troca pode interromper brevemente o som. Se a confirmação falhar, confira a saída ativa antes de tentar de novo.

Após uma troca de som confirmada, a versão 0.4.1 atualiza a rota de mídia, o HDMI-CEC e os diagnósticos sem esperar uma nova leitura de cada ajuste de imagem. O componente ainda verifica se a entrada se manteve estável e o painel continua ligado. Se a confirmação falhar, ele solicita uma leitura completa sem repetir a escrita.

Os sensores de diagnóstico de EQ0 a EQ6, modo de som, balanço, modo noturno, Dolby Atmos e atraso da saída digital vêm desabilitados por padrão. Os números são códigos brutos do Android, sem conversão para dB, milissegundos ou perfis.

### Luz ambiente e repouso

**Brilho automático por luz ambiente (SDR)** usa o sensor interno da TV e exige um sinal SDR confirmado. O interruptor começa desligado a cada recarga da integração. O componente espera duas leituras consistentes no mesmo contexto e só solicita uma mudança temporária se a diferença for de pelo menos cinco pontos de iluminação.

**Estado do sensor de luz** informa `ok`, `stale`, `saturated` ou `unavailable`. Amostras com mais de cinco segundos, valores a partir de 255 e dados inválidos deixam a iluminância indisponível e bloqueiam o ajuste automático.

**Repouso por inatividade**, em **Configuração**, usa segundos inteiros. Informe `1800` para 30 minutos. O ajuste vale para o usuário atual do Android e altera apenas `secure sleep_timeout`. O mínimo respeita o descanso de tela e o limite de 60 segundos. O máximo é de 12 horas ou o limite menor imposto pelo Android. A integração compara o tempo salvo com o efetivo e bloqueia o controle quando os valores divergem. O descanso de tela, o temporizador regressivo da TCL e o HDMI-CEC têm configurações próprias. Consulte as [opções de energia da TCL](https://support.tcl.com/tcl-google-tv-walkthrough-settings?kb_language=en_US) e o [gerenciamento de energia do Android 14](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/android14-release/services/core/java/com/android/server/power/PowerManagerService.java).

## Entradas, sinal e perfis

Com o mapa `{}`, a integração consulta `sys.tcl.inputid` e confirma a porta com os registros de hardware ou com os endereços lógico e físico da fonte HDMI-CEC ativa. Reconhece o TCL Channel Plus como `tv` quando a sessão de entrada e a janela em primeiro plano coincidem.

Um mapa preenchido substitui a detecção automática. Cadastre apenas sufixos confirmados na sua TV. Um exemplo ilustrativo é `{"HDMI1":["HW15"],"HDMI3":["HW17","HDMI300004"]}`. Para `apps`, a integração também precisa identificar o aplicativo em primeiro plano.

O **sensor de formato de vídeo** deve reportar `SDR`, `HDR10`, `HDR10+`, `Dolby Vision` ou `HLG` para a fonte em uso, com atualizações a cada 120 segundos ou menos. Sem confirmação, o formato permanece `unknown`. O nome do modo de imagem e a capacidade HDR do painel são insuficientes para determinar o sinal ativo.

Os controles manuais de imagem exigem entrada e modo confirmados. Os perfis e as curvas de luz exigem também o formato do sinal. Cada perfil salvo no HA tem uma chave composta por entrada, formato, modo e, quando aplicável, pacote do aplicativo. Assim, um perfil chamado **Cinema** pode ter valores diferentes em HDMI 1 e HDMI 2 ou em SDR e Dolby Vision. A aplicação preserva a fonte e o modo atuais.

## Ações administrativas no Home Assistant

| Ação | Uso |
|---|---|
| `tcl_picture_lab.save_preset` | Captura os ajustes disponíveis no contexto atual. |
| `tcl_picture_lab.define_preset` | Salva valores para um contexto explícito sem enviá-los à TV. |
| `tcl_picture_lab.apply_preset` | Aplica o perfil somente quando o contexto solicitado estiver ativo. |
| `tcl_picture_lab.remove_preset` | Remove um perfil do armazenamento do HA. |
| `tcl_picture_lab.temporary_backlight` | Recebe `device_id` e `level` inteiro de 0 a 100. Solicita aplicar a iluminação sem gravar o nível. A duração depende da TV. |
| `tcl_picture_lab.ambient_backlight` | Usa um sensor de lux do HA, uma curva e um contexto explícito. Pode ser chamada por uma automação, independentemente do interruptor do sensor interno. |

Os perfis podem incluir iluminação, contraste, contraste dinâmico e espaço de cor. A curva de luz do HA mantém a configuração nativa de brilho adaptativo da TCL intacta.

## Diagnóstico e limitações

A partir da versão 0.3.1, a presença de uma tela virtual não impede o reconhecimento do painel físico. A integração cruza a identificação da tela interna principal com o controlador de energia correspondente. Exige que o Android esteja acordado e estável e que o painel esteja habilitado, ligado e pronto. Uma tela virtual ligada não libera comandos se o painel estiver desligado. Uma resposta incompleta ou contraditória mantém o bloqueio.

O dispositivo inclui dois sensores na seção **Diagnóstico**, inclusive no modo de leitura. O atributo `origem` distingue dados obtidos na TV dos valores cadastrados no Home Assistant.

- **IP da TV** mostra o IPv4 observado no Wi-Fi ou na rede cabeada. Se houver vários endereços, usa o que coincide com o cadastro ADB. Sem um endereço inequívoco, recorre ao IP configurado, se houver.
- **Porta de depuração Wi-Fi** mostra exclusivamente a porta de conexão [ADB Wi-Fi com TLS](https://android.googlesource.com/platform/packages/modules/adb/+/refs/heads/main/docs/dev/adb_wifi.md). Quando o Android oculta a propriedade da porta, o componente consulta o mesmo serviço usado pela [tela de depuração sem fio do Android TV](https://android.googlesource.com/platform/packages/apps/TvSettings/+/refs/tags/android-14.0.0_r1/Settings/src/com/android/tv/settings/system/development/WirelessDebuggingFragment.java#358), somente na versão verificada do sistema. A porta pode mudar após reiniciar a TV. Quando a TV responde sem confirmar uma porta TLS ativa, o sensor fica indisponível. Ele descarta a porta de pareamento, a porta TCP clássica (geralmente 5555) e a porta cadastrada no Home Assistant.

Se a entidade ADB estiver indisponível ou em repouso, a integração pode usar um anúncio de `_adb-tls-connect._tcp.local.` recebido pelo Zeroconf do HA e associado ao IPv4 exato do cadastro. A origem **Anúncio Wi-Fi (mDNS)** indica um dado de rede que pode persistir até expirar. Sem anúncio inequívoco, a porta fica indisponível. Esta leitura é apenas informativa e nunca muda o destino da conexão nem autoriza comandos.

O IP de cadastro pode aparecer durante o repouso, sem indicar que a TV está acessível. A integração não ativa a depuração, não altera a rede e não refaz o pareamento. O IP e a porta ficam visíveis no HA e podem constar no histórico local. Oculte esses dados ao compartilhar capturas ou diagnósticos.

Consulte `adb_entity_id`, `adb_entity_state` e `confirmed_readings` no diagnóstico. O vínculo acompanha a identidade registrada da entidade ADB, inclusive após uma renomeação. Se a configuração ADB for substituída, refaça o vínculo.

Em **Diagnóstico**, `metodos_selecao` lista os seletores com comando direto disponível. O atributo `motivos_indisponibilidade` explica os bloqueios da saída de áudio, do modo de imagem, do perfil da entrada e do brilho automático. Por exemplo, o brilho automático exige SDR e fica indisponível em Dolby Vision. O seletor de perfil só oferece perfis já salvos para a combinação de entrada, formato e modo em uso.

| Estado | O que conferir |
|---|---|
| `adb_entity_not_linked` ou `adb_state_missing` | Confira a entrada ADB original e se a entidade está habilitada e carregada. |
| `adb_off` | O reprodutor indicou `off` e a TV não confirmou a tela ligada. Em HDMI, o ADB pode indicar `off` durante a reprodução. A integração consulta a energia sem despertar a TV e expõe `screen_confirmed_on`. |
| `panel_not_confirmed` | O reprodutor informou atividade, mas o painel físico não confirmou estar ligado e pronto. Confira a tela e aguarde a próxima leitura. |
| `adb_unknown`, `adb_standby` ou `adb_unavailable` | Aguarde a recuperação da entidade. As consultas são retomadas por mudança de disponibilidade ou atualização periódica. |
| `context_incomplete` | As dez leituras de imagem foram obtidas, mas falta uma parte do contexto. Confira a entrada e o formato ativo. |
| `partial_readings` | Confira quais ajustes aparecem em `confirmed_readings` antes de automatizar. |

No atributo `extra_error`, `extra_read_failed` indica falha na leitura dos recursos adicionais. As leituras de imagem podem continuar disponíveis. Se aparecer `auto_light_stopped`, o componente interrompeu o brilho automático por falha na verificação ou no ajuste. Confira a fonte, o sinal, o brilho e o sensor antes de reativá-lo.

O perfil de referência exige G08, Android 14 e o SHA-256 `c14f5ea2d1374ab5a6abeae0c6bbfa15a6a0129a12aad7908332c62fc44a4600` do JAR do serviço de imagem. A integração verifica a assinatura antes das operações Binder. Se o firmware mudar, os códigos de transação precisam ser auditados novamente. Os ajustes de imagem atuam no modo atual. O componente evita aplicar indiscriminadamente a todos os modos.

A conferência do contexto e a escrita são operações separadas. Uma troca de fonte exatamente durante o comando pode ocorrer depois da última conferência. Se uma sequência parar, verifique a TV. Alterações já aplicadas podem permanecer, pois uma reversão automática poderia atingir outra entrada.

### O que foi testado

Em uma TCL G08 com Android 14 e firmware V632, foram confirmadas as dez leituras de imagem, uma alteração reversível de iluminação do painel, a seleção da entrada HDMI e a configuração do repouso. As trocas diretas **ARC/eARC → alto-falantes → ARC/eARC**, **51 → 46 → 51** e **51 → 47 → 51** foram verificadas por ADB sem abrir os ajustes. A porta TLS foi lida novamente após um ciclo de energia. Esses resultados se limitam à unidade testada.

O sensor de luz informou tanto amostras válidas quanto saturação em ocasiões diferentes. As leituras nativas de formato de sinal foram inconclusivas, por isso o componente ainda exige um sensor externo para confirmar o formato. O brilho automático e a descoberta por mDNS foram testados em simulação.

A suíte local simula respostas da TV e do HA. Na raiz do projeto, execute com Python disponível no computador.

```powershell
python -B -m unittest discover -s tests -v
```

Ao validar outra TV, confirme as leituras antes de autorizar comandos. Teste uma mudança pequena por vez e restaure o valor inicial na mesma entrada e no mesmo modo. Para relatar problemas, informe modelo, versões, diagnóstico e passos para reproduzir. Remova endereços de rede, identificadores privados, tokens, chaves ADB e números de série.

## Fontes técnicas

- [Android Debug Bridge — documentação oficial do Home Assistant](https://www.home-assistant.io/integrations/androidtv/)
- [Implementação da ação ADB e resposta por entidade no Home Assistant Core](https://github.com/home-assistant/core/blob/dev/homeassistant/components/androidtv/services.py)
- [TCL display service — especificação comunitária do Binder](https://github.com/JJGantt/google-tv/blob/main/docs/TCL-DISPLAY-SERVICE.md)
- [Implementação de referência e assinatura do JAR](https://github.com/JJGantt/google-tv/blob/main/bin/tv)
- [Projeto de referência adicional de controle de iluminação pelo HA](https://github.com/Linkestis/tcl-google-tv-backlight-ha)
- [Identificação de entrada HDMI ativa e aliases CEC na família G08](https://github.com/Linkestis/tcl-google-tv-adb-hdmi-ha)
- [AudioSwitch — preferências de saída documentadas em outra TCL](https://github.com/needz/AudioSwitch/blob/main/app/src/main/java/local/audioswitch/Policy.java)
- [TeleQontrol — assinatura do ajuste de modo de imagem em Android 14](https://github.com/toeck98/TeleQontrol/blob/main/custom_components/teleqontrol/api/profiles/mt9653_a14.py)
- [Guia TCL de ajustes de imagem e som](https://tcl.helpjuice.com/tcl-google-tv-settings-and-user-manual-guide?kb_language=en_US)
- [Integração NXTFRAME existente e específica de outro firmware/modelo](https://github.com/pwca101/tcl_homeassistant)

O transporte ADB e a API de ações do HA têm documentação oficial. O Binder de imagem está documentado pela comunidade com engenharia reversa, sem uma API pública oficial da TCL para esse fim identificada na pesquisa.

O projeto é independente da TCL e do Home Assistant.
