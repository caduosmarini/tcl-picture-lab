# TCL Picture Lab 0.5.0

Integração experimental do Home Assistant para a TV TCL G08 com Android 14 e firmware V8-T653T01-LF1V632. A partir da versão 0.5, a integração comunica-se exclusivamente por HTTP com o **Picture Lab Bridge 0.2.0** na TV. O app Android é privado e não acompanha o download. Se você não tem o app provisionado e funcionando, permaneça na [v0.4.1](https://github.com/caduosmarini/tcl-picture-lab/releases/tag/v0.4.1).

## Instalação e atualização

1. Confira o painel do app em `http://IP_DA_TV:8787/` e abra os controles avançados. Use somente rede privada confiável, senha exclusiva e IP reservado. HTTP Basic transmite credenciais sem criptografia. Não exponha o painel à internet.
2. No Marketplace ou HACS, adicione `https://github.com/caduosmarini/tcl-picture-lab` como repositório personalizado, categoria Integração. Não houve submissão ao catálogo padrão. Instale ou atualize e reinicie o Home Assistant.
3. Em Configurações → Dispositivos e serviços, reconfigure a entrada TCL Picture Lab existente pelo aviso de autenticação ou pelo menu Reconfigurar. Na primeira instalação, adicione a integração. Informe IPv4 da TV, porta HTTP e senha do painel. Ative os ajustes somente se desejar permitir escritas. O sensor de sinal é opcional.
4. Confira a entidade Diagnóstico e as leituras. A reconfiguração preserva o ID da entrada, os identificadores das entidades correspondentes e os perfis salvos. Não exclua a entrada. Os dados de vínculo ADB e o mapa manual antigo são substituídos pela identificação do app. Para voltar à série 0.4 após migrar, restaure uma cópia da configuração anterior e a versão correspondente.

A integração não usa a entidade Android TV nem possui retorno automático ao ADB. O auxiliar do app utiliza a autorização de depuração local da própria TV. A porta HTTP é independente das portas de depuração. A inicialização após corte de energia depende do firmware disponibilizar a depuração local e manter a autorização.

## Controles e limites

- O HA consulta um conjunto de leituras a cada 30 segundos. Comandos passam pela API do app e exigem confirmação. Escritas não são repetidas em caso de erro.
- Iluminação, contraste, contraste dinâmico, espaço de cor, filtro de luz azul, modos Dolby compatíveis e leituras de imagem. A escrita de imagem requer HDMI identificada, modo confirmado e reprodutor em primeiro plano.
- Seleção HDMI, estado das quatro portas e opções de energia HDMI-CEC. CEC pode afetar outros aparelhos. Fontes internas e aplicativos sem identificação inequívoca permanecem sem confirmação.
- Saída ARC/eARC ou alto-falantes da TV, com conferência da rota de mídia. Os códigos de áudio adicionais são diagnósticos, desabilitados por padrão.
- Repouso por inatividade em segundos, respeitando os limites informados pela TV. A leitura de luz e o brilho automático dependem do sensor. O automático exige SDR verificado.
- Perfis exigem fonte, modo e sinal identificados. Para o sinal, use um sensor recente com valor sdr, hdr10, hdr10plus, dolby_vision ou hlg. A indicação de modo por si só não confirma o sinal.
- As ações administrativas `save_preset`, `define_preset`, `apply_preset`, `remove_preset`, `temporary_backlight` e `ambient_backlight` estão descritas em [services.yaml](custom_components/tcl_picture_lab/services.yaml). Um perfil pode parar após uma aplicação parcial se o contexto mudar.

## Validação

Execute `python -B -m unittest discover -s tests`. Os testes de fluxo e coordenador simulam o HA. As referências antigas do transporte ADB ficam em `tests/legacy`, fora do componente instalado.

Na TV de referência foram verificadas leituras pelo cliente HTTP e mudanças reversíveis de iluminação e modo. A disponibilidade de um controle não significa que todas as combinações de entrada, firmware ou equipamento conectado tenham sido testadas. Confira a TV antes de automatizar.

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


O projeto é independente da TCL e do Home Assistant.
