# Publicação e manutenção

A integração `tcl_picture_lab` está em `caduosmarini/tcl-picture-lab` no GitHub. Revise os arquivos, os metadados de autoria e os resultados dos testes antes de publicar.

## Atualizar o repositório personalizado

Envie o commit revisado para `main` e confira os resultados de testes, Hassfest e HACS. Publique uma release com a tag correspondente à versão do manifesto e verifique se o Marketplace oferece a atualização. Reinicie o HA quando solicitado e confira a versão ativa, os sensores e o diagnóstico. A documentação de validação do Marketplace não inclui licença entre os requisitos técnicos da instalação por URL personalizada.

## Solicitar inclusão no catálogo

- Aguardar a aprovação das três verificações no GitHub Actions. Para o catálogo, as validações HACS e Hassfest devem passar sem ignorar verificações. O validador de licença da HACS Action exige uma licença reconhecida pelo GitHub e aprovada pela OSI; enquanto o proprietário não escolher uma, essa verificação deverá falhar.
- Criar uma release GitHub da versão aprovada após as verificações (um tag isolado não basta). Manter a versão do manifesto e a da release alinhadas.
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
