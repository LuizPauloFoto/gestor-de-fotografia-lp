# Gestão de Casamentos · Luiz Paulo Fotografia

Sistema de gestão (casamentos, ensaios, batizados, aniversários e 15 anos) que roda no computador, em Python, e abre numa janela do navegador.

## Instalar (Windows)

Baixe o `Gestao-Casamentos-LP-Setup-X.Y.Z.exe` na página [Releases](../../releases) e execute. Não pede administrador, já leva o Python junto e cria o atalho na área de trabalho. Instala em `%LOCALAPPDATA%\Programs\Gestao de Casamentos LP`.

Os **dados** ficam em `%APPDATA%\Gestao de Casamentos` (fora da pasta do programa), então atualizar e reinstalar não apagam nada. Ao desinstalar, o Windows pergunta se apaga os dados também; se sim, apaga tudo MENOS a pasta `backup`. Para usar a pasta de um computador antigo, vá em Configurações > Pasta e atualização > "Usar esta pasta".

## Atualizações

O programa procura versão nova aqui no GitHub (ao abrir, e em Configurações > Pasta e atualização > Verificar agora), em dois lugares, e usa a mais nova:

1. A pasta `atualizacao/` do branch principal: `versao.json` (versão, arquivo e novidades) e o zip.
2. Os Releases, com um `.zip` de atualização e a versão na tag (ex.: `v1.0.1`).

O zip tem a pasta `programa/` (app.py, index.html...). Não leva Python, não leva dados. Ao clicar em "Atualizar agora" o programa baixa, confere, troca os arquivos (guarda os antigos em `_antes_da_atualizacao`) e reinicia sozinho.

## Publicar uma versão nova

1. Edite `programa/` e aumente `VERSAO` em `programa/app.py`.
2. `python ferramentas/publicar.py --notas "O que mudou"` gera `atualizacao/versao.json` e o zip.
3. Faça commit e push. Quem já tem o programa recebe o aviso.
4. Setup.exe (só quando mudar o instalador ou o Python; no Linux rode com NSISDIR apontando para a pasta do NSIS): `python ferramentas/publicar.py --setup python-3.12.8-embed-amd64.zip --makensis <makensis>` e anexe `dist/*.exe` a um Release.

## Rodar sem instalar

    python programa/app.py

Precisa de Python 3.8+ (usa só a biblioteca padrão; OpenCV, IA e outros motores são instalados sozinhos quando preciso).
