# TCL Picture Lab 0.2.0

Integração experimental e independente para ajustar a imagem de TVs TCL no Home Assistant usando a integração Android Debug Bridge. O componente reutiliza a entidade ADB configurada no HA e a resposta síncrona de `androidtv.adb_command`.

![Ícone do TCL Picture Lab](custom_components/tcl_picture_lab/brand/icon.png)

> **Estado experimental:** os controles foram exercitados com simuladores. A instalação em Home Assistant real e os ajustes em uma TV física ainda aguardam validação. A escrita vem desabilitada por padrão.

## Requisitos

- Home Assistant **2026.10.0 ou posterior**, pois essa versão passou a oferecer respostas síncronas para `androidtv.adb_command`. Consulte a [implementação oficial nessa versão](https://github.com/home-assistant/core/blob/2026.10.0/homeassistant/components/androidtv/services.py).
- Home Assistant 2026.10 com HACS instalado, ou Home Assistant 2026.11+ com o Marketplace integrado e acesso ao GitHub configurado.
- TV TCL com Google TV/Android TV, acesso ADB autorizado e uma entidade `media_player` da integração oficial [Android Debug Bridge](https://www.home-assistant.io/integrations/androidtv/). Uma entidade do Google Cast não fornece o transporte necessário.
- Firmware e assinatura do JAR compatíveis com o perfil de referência. O perfil documentado pela comunidade corresponde à família G08, Android 14. A compatibilidade com outros firmwares, incluindo V632, ainda não foi demonstrada.

## Instalação pelo HACS ou Marketplace

Depois que o repositório [TCL Picture Lab](https://github.com/caduosmarini/tcl-picture-lab) estiver público:

**Home Assistant 2026.10 com HACS**

1. No HACS, abra o menu de três pontos e escolha **Repositórios personalizados** (Custom repositories).
2. Informe `https://github.com/caduosmarini/tcl-picture-lab`, escolha a categoria **Integração** (Integration) e adicione o repositório.
3. Abra **TCL Picture Lab**, escolha **Download** e reinicie o Home Assistant.
4. Vá para **Configurações > Dispositivos e serviços > Adicionar integração**, procure TCL Picture Lab e selecione a entidade Android Debug Bridge da TV.
5. Mantenha a opção de escrita desabilitada até confirmar firmware e leituras. Nas opções da integração, configure somente os IDs de entrada efetivamente verificados e, se houver, o sensor de sinal.

**Home Assistant 2026.11 ou posterior**

1. Abra **Configurações > Marketplace** e conecte sua conta GitHub se solicitado.
2. Selecione **Adicionar por link** (Add from link) e cole `https://github.com/caduosmarini/tcl-picture-lab`.
3. Abra a integração, instale e siga as instruções de configuração exibidas. Reinicie, se solicitado. Se necessário, adicione TCL Picture Lab em Dispositivos e serviços e selecione a entidade ADB da TV.
4. Mantenha a escrita desabilitada até validar as leituras.

Para atualizar, use o HACS ou Marketplace e reinicie o HA quando solicitado. Para remover, primeiro exclua a entrada TCL Picture Lab em Dispositivos e serviços, depois remova o download no HACS ou Marketplace e reinicie quando solicitado. Os perfis são armazenados no Home Assistant e podem permanecer em seu armazenamento local após a remoção. A instalação manual também é possível copiando `custom_components/tcl_picture_lab` para `custom_components` da configuração do HA e reiniciando.

A instalação por repositório personalizado será possível após a publicação, mesmo antes de uma eventual inclusão no catálogo padrão do HACS. O Marketplace integrado desde 2026.11 usa o mesmo catálogo do HACS. A inclusão no catálogo tem processo próprio de revisão. Consulte o [Marketplace integrado](https://www.home-assistant.io/integrations/marketplace/) para detalhes. Consulte a [documentação de repositórios personalizados](https://www.hacs.xyz/docs/faq/custom_repositories/) e os [requisitos de inclusão no catálogo](https://www.hacs.xyz/docs/publish/include/).

## O que foi implementado

O componente cria entidades agrupadas em um dispositivo TCL Picture Lab. Com um perfil verificado e a TV acessível, faz leituras a cada 60 segundos. Em uma configuração autorizada para escrita, mostra os controles indicados abaixo. As alterações persistem no modo de imagem e na entrada de vídeo atuais.

| Ajuste | Leitura | Controle |
|---|---|---|
| Iluminação do painel (Brightness da interface TCL) | 0–100 | Slider 0–100 |
| Contraste | 0–100 | Slider 0–100 |
| Contraste dinâmico | Código efetivo | Desligado/Baixo/Alto |
| Espaço de cor | Código efetivo | Automático/Nativo/Personalizado/3D LUT |
| Nível de preto | 0–100 | Sensor |
| Matiz | Valor bruto | Sensor |
| Saturação | Valor bruto | Sensor |
| Temperatura de cor | Código efetivo | Sensor |
| Modo de imagem | Código efetivo | Sensor |
| Filtro de luz azul | Código efetivo | Sensor |

## Ajustes independentes por entrada, sinal e modo de imagem

Cada perfil salvo tem uma chave composta por entrada (`HDMI1` a `HDMI4`, TV ou aplicativos), formato do sinal (`sdr`, `hdr10`, `hdr10plus`, `dolby_vision`, `hlg`), código do modo de imagem e, quando aplicável, pacote do aplicativo. Assim é possível cadastrar vários perfis com o mesmo nome para diferentes contextos da Apple TV, console, antena e aplicativos internos. O conteúdo de cada perfil é persistido pelo mecanismo `Store` do Home Assistant.

Exemplo conceitual para a Apple TV, supondo que ela esteja na HDMI1. Os números são valores de exemplo, não calibração ou ajuste proposto para sua televisão.

| Entrada | Sinal | Modo | Perfil | Brilho |
|---|---|---:|---|---:|
| HDMI1 | SDR | 0 | Cinema | 35 |
| HDMI1 | Dolby Vision | 60 | Cinema | 80 |
| HDMI1 | HDR10 | 60 | Cinema | 70 |
| HDMI2 | SDR | 5 | Jogos | 65 |

O componente disponibiliza sensores de entrada, formato, aplicativo e modo ativos, com diagnóstico do ID bruto. Os controles diretos atuam somente no contexto corrente. A seleção de perfis disponibiliza apenas os nomes do contexto completo identificado, e corresponde aos valores efetivamente lidos. Um perfil pode ser definido e removido do armazenamento mesmo com outra entrada ativa. Ele somente é enviado à TV quando a entrada, o sinal e o modo correspondem ao solicitado.

O protocolo utiliza `getprop sys.tcl.inputid` para observar a entrada ativa e o getter Binder 27 para observar o modo de imagem. O ID bruto deve ser conferido fisicamente antes de criar o mapa de entradas nas opções da integração. Exemplo de formato para o mapa, usando IDs de outro firmware da família G08: `{"HDMI1":["HW15"],"HDMI2":["HW16"],"HDMI3":["HW17"],"HDMI4":["HW18","HDMI400008"]}`. A configuração inicial é vazia porque essa correspondência ainda não foi medida na V632. IDs alternativos de CEC só devem ser cadastrados após confirmação da porta correspondente.

Não foi encontrada referência auditada que informe o formato HDMI efetivamente ativo na V632. O componente aceita um sensor do próprio HA, selecionado nas opções, que reporte `SDR`, `HDR10`, `HDR10+`, `Dolby Vision` ou `HLG`. Esse sensor deve ser validado para a fonte de vídeo ativa e reportar com intervalo inferior a 120 segundos. Quando estiver ausente, desatualizado ou inválido, o formato é `unknown`. A capacidade HDR do painel, o ajuste HDR do menu e o sinal reproduzido são informações distintas. Uma lista de formatos suportados não fornece o formato ativo. O componente jamais converte `unknown` em SDR.

Os sliders manuais podem ajustar a entrada já mapeada e o modo atual mesmo se o formato de vídeo estiver desconhecido. Já a captura, a seleção e a aplicação de perfis, bem como o ajuste por lux, exigem que o contexto inteiro esteja identificado. O controle do modo de imagem em si continua como sensor, pois as assinaturas de escrita publicadas para outros modelos não têm compatibilidade confirmada com o perfil auditado desta integração.

Antes de cada escrita, o componente verifica novamente a assinatura do firmware, o modo de imagem e a entrada ativa. Depois da escrita, confirma a resposta e o contexto. Se a fonte ou o modo mudarem durante uma sequência, ela é interrompida e o diagnóstico indica os ajustes confirmados e eventuais resultados incertos. A interface Binder não oferece uma transação atômica de contexto e escrita; por isso não há garantia de impedir uma mudança física que ocorra exatamente durante um comando. O componente evita seguir com outros comandos ou efetuar rollback automático em outra entrada.

## Ações do Home Assistant

| Ação | Comportamento |
|---|---|
| `tcl_picture_lab.save_preset` | Captura os controles disponíveis no contexto atual, com seleção opcional dos ajustes. |
| `tcl_picture_lab.define_preset` | Define valores para um contexto explícito sem enviá-los à TV. |
| `tcl_picture_lab.apply_preset` | Aplica o perfil de um contexto explícito quando ele estiver ativo. |
| `tcl_picture_lab.remove_preset` | Remove do armazenamento um nome/contexto específico. |
| `tcl_picture_lab.ambient_backlight` | Calcula o nível de iluminação a partir de um sensor de lux, usando uma curva ajustável e diferença mínima. |

As ações ficam disponíveis no editor de automações e scripts mediante a instalação futura. A curva de lux requer um contexto explícito e pode ser configurada de maneira independente por sinal e modo, inclusive para SDR. Ela não altera a configuração nativa de brilho adaptativo da TCL, e não será acionada automaticamente até a criação de uma automação. Os valores padrão da curva são exemplos configuráveis.

## Limitações e capacidades previstas

| Capacidade | Estado nesta versão |
|---|---|
| Controle absoluto de brilho e contraste, contraste dinâmico e espaço de cor | Implementado para o JAR auditado de referência. |
| Modos e perfis separados por entrada e por SDR/HDR/Dolby Vision/HLG | Modelo, armazenamento, ações e proteção de contexto implementados; depende de identificação do sinal ativo. |
| Nível de preto, saturação, matiz, temperatura de cor e filtro de luz azul | Leitura documentada; escrita depende de auditoria específica. |
| Modo de imagem | Leitura documentada; escrita direta depende de mapeamento validado do firmware/modo. |
| Nitidez, gamma, local dimming, HDR tone mapping, MEMC, VRR e outros ajustes avançados | Inventariados para investigação; nenhum setter aceito sem assinatura e protocolo confirmados. |
| Brilho com sensor de luz ambiente | Ação implementada com curva e zona morta; requer sensor de lux e automação configurados pelo proprietário. |
| Modo de áudio com painel desligado | Há um intent `com.tcl.settings.SHOW_WINDOW`, extra `Type=AudioOnly`, usado por um launcher de terceiros para outros modelos TCL. É candidato à validação da V632; não há confirmação do serviço e do estado do painel nessa TV. |

O componente não usa `applyType=1` para aplicar indiscriminadamente a todos os modos. A documentação demonstra que esse argumento se refere a modos de imagem, e não a todas as entradas HDMI. Os perfis mantêm os ajustes independentes.

O serviço privado da TCL usa números de transação que podem mudar entre versões. O perfil de referência corresponde ao JAR auditado pelo projeto JJGantt/google-tv, a um dispositivo G08 e Android 14. O SHA-256 documentado do JAR é `c14f5ea2d1374ab5a6abeae0c6bbfa15a6a0129a12aad7908332c62fc44a4600`. A verificação acontece antes das leituras Binder e de cada ajuste. Firmware desconhecido interrompe as operações Binder. O componente registra o diagnóstico e o SHA-256 mesmo quando o perfil não corresponde.

O perfil de referência tem documentação pública de terceiros. Sua compatibilidade com o firmware V632 ainda depende de uma coleta ADB e da assinatura real do JAR. Se a assinatura divergir, é necessário auditar os códigos de transação e os valores dessa versão antes de definir um novo `DisplayProfile`. Uma assinatura recém-observada, por si só, não prova a compatibilidade.

Uma escrita exige que a opção de ajustes esteja habilitada, que o perfil seja compatível e que o controle tenha uma leitura válida. O comando é verificado por nova leitura. Uma resposta divergente gera erro. Ajustes repetidos para o mesmo valor não geram uma nova escrita. O componente não reproduz teclas para navegar em menus.

## Testes offline

No Windows, usando Python já disponível, executar dentro desta pasta:

```powershell
python -B -m unittest discover -s tests -v
```

Nesta versão, 63 testes automatizados passaram no Python 3.13. Eles abrangem a estrutura do pacote para HACS, metadados, traduções, ícones e ciclo de configuração simulado, além dos testes de protocolo anteriores, a detecção e validação de entrada, aliases CEC confirmados, formatos desconhecidos, armazenamento e recarga de perfis independentes, bloqueio por mudança de HDMI ou modo, falha parcial, curva ambiente, e testes da coordenação usando serviço Home Assistant e TV emulados. Os arquivos Python, JSON e YAML também passaram por análise sintática.

As respostas de ADB e do serviço HA são simuladas nos testes. O Home Assistant real, seu fluxo de configuração, os controles da interface e a TV física ainda não foram executados ou instalados. A assinatura utilizada em teste é a assinatura publicada do perfil de referência injetada no simulador, não uma medição do firmware V632.

## Validação em uma TV física

1. Obter o modelo comercial, a versão Android e confirmar a TV selecionada na rede. Habilitar e autorizar a depuração somente com a aprovação do usuário.
2. Usar a integração oficial Android Debug Bridge e obter a resposta de `sha256sum /system_ext/framework/com.tcl.tv.display.jar`, além das propriedades de identificação com `getprop`.
3. Comparar o SHA e a plataforma. Se o perfil não corresponder, investigar a documentação ou auditar especificamente a interface do firmware dessa TV, sem executar setters desconhecidos.
4. Instalar conforme as instruções acima e manter a opção de ajustes desabilitada.
5. Com a Apple TV em uso, registrar o ID bruto e conferir a porta HDMI real. Fazer o mesmo para as demais fontes de interesse. Confirmar leituras exibidas com os valores do menu da TV em SDR, HDR10 e Dolby Vision, conforme suportado pelo equipamento. Investigar um indicador do sinal ativo com coleta de diagnóstico autorizada, antes de habilitar perfis automáticos.
6. Mediante autorização para ajustes, habilitar a opção, testar uma alteração pequena de brilho, conferir o painel e restaurar o valor original. Repetir para contraste, contraste dinâmico e espaço de cor. Confirmar que outra entrada e outro modo conservam seus valores; repetir após standby e mudança de fonte.
7. Auditar os comandos dos demais ajustes de imagem para a versão V632. Para Audio Only, verificar primeiro a presença do serviço de configuração; testar somente com confirmação visual do painel e manutenção do áudio. A disponibilidade depende do modelo e firmware.

## Relatos de problemas

Ao abrir um issue, informe a versão do Home Assistant, da integração, o modelo comercial e a versão de firmware da TV, o erro observado e os passos para reproduzi-lo. Remova endereços de rede, IDs de entidades privados, tokens, chaves ADB, números de série e outros dados pessoais dos logs e capturas.

## Fontes técnicas

- [Android Debug Bridge — documentação oficial do Home Assistant](https://www.home-assistant.io/integrations/androidtv/)
- [Implementação da ação ADB e resposta por entidade no Home Assistant Core](https://github.com/home-assistant/core/blob/dev/homeassistant/components/androidtv/services.py)
- [TCL display service — especificação comunitária do Binder](https://github.com/JJGantt/google-tv/blob/main/docs/TCL-DISPLAY-SERVICE.md)
- [Implementação de referência e assinatura do JAR](https://github.com/JJGantt/google-tv/blob/main/bin/tv)
- [Projeto de referência adicional de controle de iluminação pelo HA](https://github.com/Linkestis/tcl-google-tv-backlight-ha)
- [Identificação de entrada HDMI ativa e aliases CEC na família G08](https://github.com/Linkestis/tcl-google-tv-adb-hdmi-ha)
- [Exemplo de Audio Only em outros modelos TCL](https://github.com/egyjs/afnon-android-tv-launcher/blob/main/app/src/main/java/tv/afnon/home/ScreenOffActivity.java)
- [Guia TCL de ajustes de imagem e som](https://tcl.helpjuice.com/tcl-google-tv-settings-and-user-manual-guide?kb_language=en_US)
- [Integração NXTFRAME existente e específica de outro firmware/modelo](https://github.com/pwca101/tcl_homeassistant)

O transporte ADB e a API de ações do HA têm documentação oficial. O Binder de imagem está documentado pela comunidade com engenharia reversa, sem uma API pública oficial da TCL para esse fim identificada na pesquisa.

O projeto é independente da TCL e do Home Assistant.
