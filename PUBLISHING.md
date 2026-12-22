# Publicação e manutenção

O domínio `tcl_picture_lab` e a versão `0.2.0` identificam esta integração experimental. O destinatário previsto é `caduosmarini/tcl-picture-lab` no GitHub. Revise a documentação e os arquivos que serão enviados antes de publicar.

## Preparar o repositório no GitHub

Quando aprovada a publicação, criar um repositório público com issues habilitadas, descrição `Experimental local TCL picture controls for Home Assistant via Android Debug Bridge` e os tópicos `home-assistant`, `hacs`, `home-assistant-integration`, `tcl`, `android-tv`.

Publicar a branch `main` com os arquivos revisados. A partir desse momento o repositório poderá ser adicionado por URL ao HACS ou Marketplace, conforme o README. Verificar de fato essa instalação em um ambiente de teste. A documentação de validação do Marketplace não inclui licença entre os requisitos técnicos da instalação por URL personalizada.

## Solicitar inclusão no catálogo

- Aguardar a aprovação das três verificações no GitHub Actions. Para o catálogo, as validações HACS e Hassfest devem passar sem ignorar verificações. O validador de licença da HACS Action exige uma licença reconhecida pelo GitHub e aprovada pela OSI; enquanto o proprietário não escolher uma, essa verificação deverá falhar.
- Criar uma release GitHub real da versão `0.2.0` após as verificações (um tag isolado não basta). Manter a versão do manifesto e a da release alinhadas.
- Validar a instalação e o comportamento em Home Assistant, incluindo leituras, escrita opt-in, troca de fonte, perfis e atualização. Documentar os modelos e firmwares efetivamente testados.
- Confirmar que o domínio não conflita com uma integração do Home Assistant Core e que a descrição e os tópicos estão configurados.
- O mantenedor ou colaborador principal deve abrir um pull request editável em `hacs/default`, acrescentando `caduosmarini/tcl-picture-lab` em ordem alfabética no arquivo `integration` a partir de uma branch nova do fork. Aguardar revisão e aprovação.

Referências oficiais:

- [Requisitos gerais HACS](https://www.hacs.xyz/docs/publish/start/)
- [Requisitos para integrações](https://www.hacs.xyz/docs/publish/integration/)
- [Inclusão no catálogo](https://www.hacs.xyz/docs/publish/include/)
- [Validações de instalação do Marketplace](https://contributors.home-assistant.io/marketplace/reference/validation/)
- [Validador de licença da HACS Action](https://github.com/hacs/integration/blob/main/custom_components/hacs/validate/license.py)
- [Publicação no Marketplace](https://contributors.home-assistant.io/marketplace/guides/integrations/)
