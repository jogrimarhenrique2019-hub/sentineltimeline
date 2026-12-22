# Sentinel Timeline

Sentinel Timeline é um plugin para QGIS que pesquisa cenas Sentinel-2 no Earth Search
(padrão, sem necessidade de cadastro) ou no Copernicus Data Space, organiza os
resultados cronologicamente e permite visualizar ou baixar composições raster para
uma área de interesse.

Versão atual: **0.7.0**

Autor: **Jogrimar Henrique**  
Contato: **jogrimarhenrique2019@gmail.com**

A documentação principal em inglês está em [README.md](README.md).

## Requisitos

- QGIS 3.34 ou posterior, incluindo o QGIS 4;
- acesso HTTPS ao serviço de imagens selecionado;
- uma camada vetorial de polígonos válida;
- credenciais de cliente OAuth2 para operações protegidas do Copernicus Data Space.

A pesquisa no catálogo Earth Search e o acesso aos COGs não exigem conta. A pesquisa
no catálogo Copernicus Data Space é pública, enquanto prévias processadas e downloads
podem exigir autenticação.

## Instalação segura

Guarde o arquivo ZIP em `Downloads`, `Documentos` ou outra pasta fora do diretório de
plugins do QGIS. Não mantenha a única cópia do instalador dentro da pasta ativa do
plugin: ao desinstalar um plugin, o QGIS pode remover essa pasta inteira.

1. No QGIS, abra **Complementos > Gerenciar e Instalar Complementos**.
2. Selecione **Instalar a partir do ZIP**.
3. Escolha o ZIP mais recente do Sentinel Timeline.
4. Confirme a instalação e ative **Sentinel Timeline**.
5. Reinicie o QGIS se uma versão anterior estava carregada.

## Configuração OAuth2 do Copernicus

Crie um cliente OAuth no Copernicus Data Space e obtenha seu identificador e segredo.
No painel do plugin:

1. clique em **Acesso...**;
2. informe o `client_id`;
3. armazene o `client_secret` usando o sistema de autenticação do QGIS;
4. salve as configurações e teste a autenticação.

Nunca inclua o segredo em projeto `.qgz`, ZIP do plugin, captura de tela, arquivo de
código ou relato de problema. Dependendo da configuração do QGIS, pode ser necessário
definir ou desbloquear a senha mestra do gerenciador de autenticação. Se a organização
usar um cliente OAuth público ou outro fluxo, use somente valores e endpoints
aprovados pelo administrador do Copernicus Data Space.

## Uso

1. Adicione ao projeto uma camada de polígonos.
2. Selecione-a em **Camada de polígonos**.
3. Opcionalmente selecione feições e clique em **Usar feições selecionadas**. Sem
   seleção, o plugin usa as feições indicadas pela interface.
4. Defina o período e o percentual máximo de nuvens. No Earth Search, mantenha
   **Medir a nuvem só dentro da área** marcado para aplicar o limite aos seus
   polígonos.
5. Clique em **Buscar imagens**.
6. Navegue com **Anterior**, **Próxima** ou **Reproduzir**.
7. Escolha cor natural (RGB), falsa-cor, NDVI ou uma banda individual disponível.
8. Use **Visualizar** para uma camada temporária ou **Baixar GeoTIFF** para criar um
   arquivo local na resolução escolhida.
9. Use **Manter camada** para preservar uma prévia no projeto ou baixe o GeoTIFF para
   armazenamento permanente.

Antes de uma busca grande, teste uma área pequena e um intervalo curto. O custo de
processamento, o tempo de resposta e o tamanho do GeoTIFF aumentam com a área, a
quantidade de cenas e a resolução.

## Modo Análise

Para a data selecionada, a aba **Análise** gera um único GeoTIFF científico alinhado
de 10 metros. Suas quatro bandas compartilham a mesma grade, extensão e SRC:

1. `B04_RED` — reflectância de superfície no vermelho;
2. `B08_NIR` — reflectância de superfície no infravermelho próximo;
3. `NDVI` — `(B08 - B04) / (B08 + B04)`, em ponto flutuante;
4. `DATA_MASK` — máscara de pixels válidos.

O arquivo registra data de aquisição, cenas, plataforma, coleção, nível L2A,
resolução, cobertura de nuvens da cena informada pelo catálogo e fórmula do NDVI. Uma
cópia legível desses metadados também é salva em `.tif.metadata.json`.

Depois do download, selecione o produto em **Análise** e use **Exportar estatísticas
por polígono**. O CSV contém contagem de pixels NDVI válidos, média, mediana,
desvio-padrão, mínimo, máximo, percentual válido, data e cobertura de nuvens do
catálogo. Somente os polígonos selecionados são processados. A cobertura de nuvens do
catálogo descreve a cena completa, não uma medição dentro de cada polígono;
`valid_pct` é calculado individualmente. Quando a busca mediu, `area_cloud_pct` traz
a nuvem dentro de toda a seleção, e `cloud_mask` informa as classes SCL retiradas do
NDVI.

### NDVI ao longo do tempo

Depois de uma busca no Earth Search, **Gerar gráfico de NDVI** mede cada polígono em
todas as datas da lista, sem baixar as cenas. Nuvens e sombras ficam sempre de fora.
Na janela do gráfico, escolha o atributo que dá nome aos polígonos e o mínimo de área
limpa para uma data contar, e exporte a série em CSV ou PNG.

Polígonos muito pequenos têm poucos pixels de 10 m, e a SCL pode não ver nuvens finas:
confira quedas inesperadas na imagem daquela data.

## Rede, proxy e certificados

O plugin usa dois caminhos de rede:

- as requisições STAC e da Process API do Copernicus usam a infraestrutura de rede do
  QGIS. Elas seguem as configurações de proxy, certificados e autenticação de rede em
  **Configurações > Opções > Rede**;
- a leitura dos COGs do Earth Search usa GDAL `/vsicurl`. Ela pode depender das
  configurações de proxy e de autoridades certificadoras do sistema operacional ou
  do GDAL, que podem ser diferentes das configurações de rede do QGIS.

Se uma requisição ao catálogo ou à Process API do Copernicus falhar:

1. verifique se a URL do serviço correspondente é acessível por HTTPS;
2. confira o proxy do QGIS, inclusive suas credenciais;
3. confirme que as autoridades certificadoras corporativas são confiáveis pelo QGIS;
4. valide data, hora e fuso horário do computador;
5. tente novamente e preserve os detalhes técnicos exibidos pelo erro;
6. se a pesquisa funcionar mas o processamento Copernicus falhar, revise as
   credenciais OAuth2.

Se a pesquisa Earth Search funcionar, mas a prévia ou o download COG falhar, verifique
também o proxy e a confiança em autoridades certificadoras do sistema operacional e
do GDAL, além do acesso do firewall ao host do asset. Não desative a validação TLS
como solução. Em redes gerenciadas, solicite ao administrador o proxy e o certificado
raiz corretos.

## Cache

O plugin mantém cache local com limite de tamanho para reduzir transferências
repetidas. **Limpar cache** remove somente dados temporários gerenciados pelo plugin;
não remove GeoTIFFs que o usuário salvou explicitamente. URLs de cenas e tokens podem
expirar e exigir nova consulta ou autenticação.

## Limitações conhecidas

- A compatibilidade é declarada para QGIS 3.34 até 4.x, mas não há garantia para toda
  combinação de versão do QGIS e sistema operacional.
- Earth Search, catálogo, autenticação e APIs de processamento do Copernicus são
  serviços externos que podem mudar, ficar indisponíveis ou aplicar limites.
- A cobertura de nuvens do catálogo descreve a cena. Estimativas por área baseadas em
  SCL dependem da disponibilidade e da resolução desse produto.
- No Copernicus, o limite da busca usa a nuvem da cena inteira, e o gráfico de NDVI não
  está disponível.
- Geometrias muito grandes ou inválidas podem ser rejeitadas ou exigir muita memória.
- Mosaicos podem apresentar diferenças radiométricas entre datas ou órbitas.
- Reprojeção, recorte e arredondamento de pixels podem alterar ligeiramente a borda do
  raster final.
- Uma prévia não substitui validação científica nem controle de qualidade.
- O cancelamento é cooperativo; uma operação de rede em andamento pode levar alguns
  instantes para parar.

## Privacidade e segurança

A geometria da área selecionada e os parâmetros da consulta são enviados ao catálogo
escolhido. Requisições de processamento Copernicus também enviam as informações
necessárias para gerar o raster solicitado; no Earth Search, os dados COG são lidos
das URLs de assets retornadas pelo catálogo. Revise as regras da organização antes de
consultar áreas sensíveis. Nunca compartilhe segredos OAuth2 nem o banco de
autenticação do QGIS.

## Validação para desenvolvedores

Na raiz do plugin:

```powershell
python scripts/validate_package.py .
```

Para testar a importação no Python fornecido pelo QGIS:

```powershell
python scripts/smoke_qgis.py .
```

O segundo comando precisa ser executado em um ambiente em que os módulos `qgis` e
`PyQt` estejam disponíveis, como o OSGeo4W Shell ou o console Python do QGIS.

## Licença e assets

Sentinel Timeline é licenciado sob **GPL-2.0-or-later**. Consulte [LICENSE](LICENSE).

O autor confirmou os direitos necessários para distribuir o ícone incluído no plugin.

## Links

- Repositório: <https://github.com/jogrimarhenrique2019-hub/sentineltimeline>
- Relatos de problemas: <https://github.com/jogrimarhenrique2019-hub/sentineltimeline/issues>
