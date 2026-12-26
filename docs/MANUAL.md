# Manual do YouTube Downloader

Guia de uso e operação do sistema: baixar, organizar, reproduzir e transcrever áudios e vídeos do YouTube e do Instagram.

> As telas deste manual usam títulos, artistas e capas fictícios.

## Sumário

1. [Visão geral](#1-visão-geral)
2. [Instalação](#2-instalação)
3. [Conhecendo a tela](#3-conhecendo-a-tela)
4. [Baixar áudios, vídeos e playlists](#4-baixar-áudios-vídeos-e-playlists)
5. [Áudios](#5-áudios)
6. [Vídeos e coleções](#6-vídeos-e-coleções)
7. [Transcrições](#7-transcrições)
8. [Pastas](#8-pastas)
9. [Álbuns](#9-álbuns)
10. [Categorias](#10-categorias)
11. [Trilhas de estudo](#11-trilhas-de-estudo)
12. [Operação e manutenção](#12-operação-e-manutenção)
13. [Segurança](#13-segurança)
14. [Solução de problemas](#14-solução-de-problemas)
15. [Referências técnicas](#15-referências-técnicas)

---

## 1. Visão geral

O sistema roda no seu computador ou servidor e é usado pelo navegador. Com ele, você pode:

| Tarefa | Onde |
|---|---|
| Baixar um áudio, um vídeo ou uma playlist inteira | **Download** |
| Ouvir e assistir, continuando de onde parou nos vídeos | **Áudios**, **Vídeos**, **Álbuns** |
| Transformar a fala em texto, buscar nele e baixá-lo | **Transcrições** |
| Organizar arquivos em uma árvore | **Pastas** |
| Marcar assuntos e filtrar por eles | **Categorias** (nas listas) |
| Montar uma sequência de estudo com anotações | **Trilhas** |

### Como as formas de organizar se diferenciam

| | Para que serve | Uma mídia pode estar em várias? |
|---|---|---|
| **Pasta** | Guardar arquivos em uma árvore | Não |
| **Álbum** | Faixas de áudio numeradas, com capa e artista | Não |
| **Coleção** | Vídeos numerados como episódios | Não |
| **Categoria** | Marcar o assunto | Sim |
| **Trilha** | Definir uma ordem de estudo | Sim |

Álbuns e coleções são tipos especiais de pasta. Por isso, cada mídia fica em **uma** pasta, **um** álbum ou **uma** coleção por vez.

---

## 2. Instalação

### 2.1. Com Docker (recomendado)

Requisitos: Docker com Compose e Git. O FFmpeg e o Node.js já vêm na imagem.

1. Baixe o projeto:

   ```bash
   git clone https://github.com/marvinbraga/youtube_downloader.git
   cd youtube_downloader
   ```

2. Crie o arquivo de configuração:

   ```bash
   cp .env.example .env
   openssl rand -hex 32    # gera um valor para SECRET_KEY
   ```

3. Edite o `.env` e preencha pelo menos:

   ```env
   SECRET_KEY=valor_gerado_no_passo_anterior
   GROQ_API_KEY=sua_chave_do_groq
   ```

   Sem `SECRET_KEY`, o sistema não inicia. Sem `GROQ_API_KEY`, tudo funciona, menos as transcrições.

4. Suba o serviço:

   ```bash
   docker compose up -d --build app
   ```

5. Abra <http://localhost:8000>. O selo **Conectado**, no topo, confirma que está tudo certo.

> **Use a porta 8000, no mesmo computador.** O web client chama sempre `http://localhost:8000`. Com outra porta em `APP_PORT`, ou aberto a partir de outro aparelho, ele não encontra o servidor. Para mudar isso, altere `API_BASE_URL` no início de `web_client/js/app.js` e reconstrua a imagem. Para outros aparelhos, veja também [Segurança](#13-segurança).

### 2.2. Sem Docker

Requisitos: Python 3.10 a 3.12, [uv](https://docs.astral.sh/uv/), FFmpeg e Node.js 22 ou superior.

```bash
uv sync
cp .env.example .env     # preencha SECRET_KEY e GROQ_API_KEY
uv run uvicorn app.uwtv.main:app --host 127.0.0.1 --port 8000
```

### 2.3. Configurações do `.env`

| Variável | Obrigatória | Para que serve |
|---|---|---|
| `SECRET_KEY` | Sim | Assina os acessos. Use 32 bytes ou mais |
| `GROQ_API_KEY` | Para transcrever | Chave do provedor Groq |
| `AUTHORIZED_CLIENTS` | Não | Quem pode usar a API; veja [Segurança](#13-segurança) |
| `YT_COOKIES_FILE` | Não | Cookies do YouTube, para vídeos restritos |
| `INSTAGRAM_COOKIES_FILE` | Não | Cookies do Instagram, para conteúdo privado |
| `STORAGE_BACKEND` | Não | `local` (padrão) ou `s3` |

O [README](../README.md) detalha todas as opções, inclusive o armazenamento em S3. O número máximo de itens por playlist (500) e a quantidade de transcrições simultâneas (1) ficam no `docker-compose.yml`.

### 2.4. Cookies para conteúdo restrito

Vídeos com restrição de idade, privados ou só para membros exigem os cookies da sua conta:

1. No navegador em que você está conectado, exporte os cookies em formato Netscape (por exemplo, com a extensão "Get cookies.txt LOCALLY").
2. Salve o arquivo em `cookies/youtube.txt`, na pasta do projeto.
3. No `.env`, use o caminho **de dentro do container**: `YT_COOKIES_FILE=/app/cookies/youtube.txt`.
4. Aplique com `docker compose up -d app`.

Se o caminho estiver errado, o sistema não inicia. A opção `YT_COOKIES_FROM_BROWSER` só funciona sem Docker, porque o container não enxerga o seu navegador.

> Cookies dão acesso à sua conta. Nunca envie esse arquivo a outras pessoas nem ao Git.

---

## 3. Conhecendo a tela

![Tela inicial, com as sete abas e os formulários de download](images/manual/01-download.webp)

- **Abas:** Download, Áudios, Vídeos, Transcrições, Pastas, Álbuns e Trilhas.
- **Selo de conexão:** mostra se a página está conectada ao servidor.
- **Botão de sol ou lua:** alterna entre tema claro e escuro. A escolha fica salva no navegador.
- **Avisos:** aparecem no canto superior direito e informam o resultado de cada ação.

![Aba Álbuns no tema escuro](images/manual/26-tema-escuro.webp)

### Botões que se repetem nas listas

| Botão | Ação |
|---|---|
| Etiqueta | Marcar categorias |
| Placa de direção | Adicionar a uma trilha de estudo |
| Pilha com *play* | Adicionar o vídeo a uma coleção |
| Seta circular (no topo) | Atualizar a lista |
| Barras (no topo) | Ver os mais tocados |
| Lixeira | Excluir |

Passe o mouse sobre qualquer botão para ver o nome.

### Atalhos de teclado

| Tecla | Ação |
|---|---|
| `/` | Ir para a busca da aba atual |
| `Esc` | Limpar a busca |

---

## 4. Baixar áudios, vídeos e playlists

### Um áudio

1. Na aba **Download**, cole o endereço em **Download de Áudio**.
2. Mantenha **Alta qualidade (320kbps)** marcada, se quiser.
3. Para incluir a faixa em um álbum existente, marque **Adicionar a um álbum** e escolha qual.
4. Clique em **Baixar Áudio**.

### Um vídeo

1. Cole o endereço em **Download de Vídeo**.
2. Escolha a resolução, de 360p a 4K, ou **Melhor disponível**.
3. Clique em **Baixar Vídeo**.

### Uma playlist

Use os mesmos campos. O que decide é o endereço:

| Endereço | Resultado |
|---|---|
| `youtube.com/playlist?list=...` | Baixa a playlist inteira |
| `youtube.com/watch?v=...&list=...` | Baixa só aquele vídeo |

- Em **Download de Áudio**, a playlist vira um **álbum**.
- Em **Download de Vídeo**, vira uma **coleção**.
- Itens que você já tem não são baixados de novo. Ao repetir a mesma playlist, o álbum ou a coleção existente é reaproveitado.
- O limite é de 500 itens. Uma playlist maior é recusada, e não cortada.
- Ao final de uma playlist de áudio, as faixas que falharam são retiradas do álbum.

### Acompanhar o progresso

![Dois downloads em andamento, com barra e percentual](images/manual/02-download-progresso.webp)

Perto do fim, o status muda para **Convertendo...**, enquanto o arquivo é preparado. Os áudios são baixados dois por vez; os demais aguardam, e uma falha é tentada de novo até três vezes.

---

## 5. Áudios

![Lista de áudios com um item tocando](images/manual/03-audios.webp)

- **Buscar:** por título, palavras-chave ou endereço.
- **Ordenar:** por data, mais ouvidos, ouvidos recentemente, título ou tamanho.
- **Filtrar:** por categoria, inclusive **Sem categoria**.
- **Tocar:** clique no item ou no botão vermelho.
- **Copiar caminho:** o ícone ao lado do caminho copia a localização do arquivo.
- **Excluir:** a lixeira apaga o arquivo **definitivamente**, depois de uma confirmação.

### Reprodutor

![Barra do reprodutor de áudio](images/manual/04-player.webp)

A barra é a mesma nas abas Áudios e Álbuns. Da esquerda para a direita: aleatório, anterior, tocar ou pausar, próxima, repetir, velocidade (de 0,5x a 2x), mudo e volume. A velocidade e o volume ficam salvos no navegador.

### Mais tocados

![Janela com os áudios mais tocados](images/manual/05-mais-tocados.webp)

O botão de barras mostra os áudios e vídeos mais reproduzidos. Uma reprodução conta depois de 30 segundos ouvidos, ou da metade, se a mídia for mais curta. Avançar pela barra não soma tempo.

---

## 6. Vídeos e coleções

![Aba Vídeos: continuar assistindo, coleções e avulsos](images/manual/06-videos.webp)

A aba tem três partes:

- **Continuar assistindo:** até quatro vídeos que você começou e não terminou.
- **Coleções:** vídeos agrupados e numerados.
- **Avulsos:** vídeos fora de coleções.

### Assistir

![Vídeo em reprodução, com os botões de episódio](images/manual/08-video-tocando.webp)

- O vídeo recomeça de onde parou.
- Ele recebe o selo **Assistido** ao chegar a 95% ou quando faltam menos de 30 segundos.
- Em uma coleção, as setas levam ao episódio anterior ou ao próximo. Ao terminar, o próximo começa em 5 segundos; clique em **Cancelar** para impedir.

> O progresso fica salvo **neste navegador**. Em outro navegador, ou depois de limpar os dados do site, ele não aparece.

### Coleções

![Coleção com capa, botões e episódios numerados](images/manual/07-colecao.webp)

Uma coleção nasce de uma playlist de vídeo ou pelo botão **Nova coleção**. Para adicionar um vídeo:

1. Clique no botão de coleção, na linha do vídeo.
2. Escolha uma coleção ou crie outra ali mesmo.

Se o vídeo já estiver em uma coleção, ele muda de lugar. Na mesma janela, **Tirar da coleção** devolve o vídeo aos avulsos.

**Editar** altera nome e descrição. **Excluir** apaga só a coleção: os vídeos continuam em **Avulsos**.

---

## 7. Transcrições

![Aba Transcrições com filtros e lista](images/manual/09-transcricoes.webp)

### 7.1. Transcrever uma mídia

1. Escolha o **idioma falado** na mídia.
2. Clique no botão vermelho da linha.
3. Acompanhe o status:

| Status | Significado |
|---|---|
| Não transcrito | Ainda não há texto |
| Aguardando | Está na fila |
| Em andamento | Está sendo transcrita |
| Transcrito | O texto está pronto |
| Falhou | Houve um erro; o motivo aparece na linha |

As transcrições são feitas uma por vez. Você pode fechar a página: a fila continua no servidor.

> **Provedor.** As transcrições usam o **Groq**. A API também aceita OpenAI, FasterWhisper e Whisper local, mas os pacotes deles não vêm instalados e, por isso, não aparecem na tela.
>
> O Groq é um serviço externo: o áudio é enviado a ele, e o uso está sujeito aos limites e preços da sua conta.

### 7.2. Encontrar uma mídia

Os filtros podem ser combinados:

- **Tipo:** todos, áudio ou vídeo.
- **Categoria:** uma categoria ou **Sem categoria**.
- **Transcrito:** Todos, Sim ou Não, com a quantidade de cada um. **Não** inclui os itens na fila e os que falharam.
- **Busca:** em **Título**, procura no nome da mídia; em **Conteúdo**, procura dentro dos textos e mostra o trecho.

![Busca por conteúdo, com o trecho destacado](images/manual/11-busca-conteudo.webp)

### 7.3. Ler, copiar e baixar

![Transcrição aberta em uma janela](images/manual/10-transcricao-aberta.webp)

- **Olho:** abre o texto, com as opções de copiar e baixar.
- **Seta para baixo, na linha:** baixa um arquivo `.md` direto.
- **Baixar .zip:** baixa as selecionadas que já têm texto ou, sem seleção, todas as filtradas que têm.

O nome do arquivo é uma versão simplificada do nome da mídia. Por exemplo, `Aula 1 - O céu a olho nu.mp4` gera `aula-1-o-ceu-a-olho-nu.md`.

O painel no topo guarda a última transcrição aberta. Ele começa recolhido; use a seta para expandir.

### 7.4. Transcrever em lote

1. Use os filtros para chegar às mídias desejadas; por exemplo, **Transcrito: Não**.
2. Marque as linhas ou **Selecionar todas as filtradas**, que inclui também as que ainda não apareceram na tela.
3. Clique em **Transcrever selecionadas**.
4. Confira quantidade, provedor e idioma, e confirme.

![Confirmação do lote, com quantidade, provedor e idioma](images/manual/13-lote-confirmacao.webp)

As que já têm texto ou estão na fila ficam de fora. Depois do envio, um resumo mostra quantas foram enviadas, puladas ou falharam.

> Antes de um lote grande, teste com duas ou três mídias. Assim você confere a qualidade do texto e o consumo no provedor.

### 7.5. Acompanhar e cancelar a fila

![Fila com um item em andamento e os demais aguardando](images/manual/14-fila.webp)

- **Um item:** clique na lixeira da linha.
- **Todos os que aguardam:** clique em **Cancelar fila**.

![Confirmação do cancelamento da fila](images/manual/15-cancelar-fila.webp)

**Cancelar fila** não interrompe a transcrição em andamento nem apaga textos existentes.

### 7.6. Falhas

![Linha com o motivo da falha e o botão Tentar novamente](images/manual/12-falha.webp)

Leia o motivo e clique em **Tentar novamente**. Falhas antigas podem mostrar "Motivo não registrado".

### 7.7. Transcrever novamente

Em uma mídia já transcrita, o botão de setas circulares refaz o texto, por exemplo com outro idioma. O texto atual só é trocado quando o novo fica pronto. Se a nova tentativa falhar ou for cancelada, o atual é mantido.

### 7.8. Se o servidor reiniciar

- Os itens que **aguardavam** voltam à fila, na mesma ordem e com as mesmas opções.
- O item que estava **em andamento** aparece como **Falhou**. Clique em **Tentar novamente**.
- Uma **retranscrição** interrompida volta a **Transcrito**, com o texto anterior. Peça de novo, se quiser.

---

## 8. Pastas

![Aba Pastas com a árvore à esquerda](images/manual/16-pastas.webp)

Clique em uma pasta para abri-la e use o caminho no topo ou **Voltar** para subir. Álbuns e coleções também aparecem aqui.

![Pasta aberta, com subpasta, itens e itens sem pasta](images/manual/17-pasta-aberta.webp)

### Criar uma pasta

1. Abra a pasta onde a nova deve ficar, ou permaneça na raiz.
2. Clique em **Nova Pasta**.
3. Informe o nome e, se quiser, descrição, cor e ícone.

![Janela de nova pasta](images/manual/18-nova-pasta.webp)

### Mover itens

- **Um item:** clique no botão de mover e escolha o destino.
- **Vários:** marque as caixas e clique em **Mover Selecionados**.
- **Tirar da pasta:** clique no **X** laranja. O arquivo não é apagado.

O quadro **Itens sem Pasta** mostra o que ainda não foi organizado.

### Excluir uma pasta

Só é possível excluir pastas vazias. Mova antes os itens e exclua as subpastas.

---

## 9. Álbuns

![Lista de álbuns](images/manual/19-albuns.webp)

Cada playlist de áudio baixada vira um álbum. Abra um para:

- **Tocar tudo** ou começar por uma faixa.
- **Buscar** e **ordenar** as faixas. A ordem escolhida fica salva no navegador.
- **Atualizar artistas**, para preencher os que faltam.
- **Remover erros**, opção exibida quando alguma faixa falhou no download.

![Álbum aberto, com capa, faixas e reprodutor](images/manual/20-album.webp)

Para acrescentar uma faixa a um álbum, use **Adicionar a um álbum** na aba Download.

---

## 10. Categorias

Categorias são etiquetas coloridas para áudios e vídeos. Uma mídia pode ter várias.

### Criar e editar

Clique na etiqueta no topo das abas Áudios ou Vídeos, ou em **Categorias**, na aba Trilhas.

![Janela de gerenciamento de categorias](images/manual/23-categorias.webp)

- Escolha a cor, digite o nome e clique em **Criar**.
- Altere nome e cor direto na lista.
- Excluir uma categoria remove só a marcação. As mídias continuam.

### Marcar uma mídia

Clique na etiqueta da linha, escolha as categorias e clique em **Salvar**.

![Marcação de categorias em uma mídia](images/manual/24-marcar-categorias.webp)

Pastas, álbuns, coleções e trilhas mostram um resumo das categorias das mídias que contêm.

---

## 11. Trilhas de estudo

Uma trilha é uma sequência de vídeos, áudios e transcrições para estudar em ordem.

![Lista de trilhas com o progresso](images/manual/21-trilhas.webp)

### Montar uma trilha

1. Clique em **Nova trilha** e informe nome, descrição e cor.
2. Em qualquer mídia, clique no botão da placa de direção.
3. Escolha se quer adicionar a **Mídia** ou a **Transcrição**.
4. Clique em **Adicionar** na trilha desejada.

![Janela para adicionar uma mídia a uma trilha](images/manual/25-adicionar-trilha.webp)

A mesma mídia pode entrar duas vezes: uma para assistir ou ouvir e outra para ler.

### Estudar

![Trilha aberta, com itens concluídos e anotações](images/manual/22-trilha.webp)

- **Começar** ou **Continuar** abre o próximo item pendente.
- A caixa à esquerda marca o item como concluído e atualiza o progresso.
- O botão de anotação guarda um comentário no item.
- As setas mudam a ordem, e o **X** tira o item da trilha.

Excluir uma trilha, ou tirar um item dela, não apaga nenhuma mídia.

---

## 12. Operação e manutenção

Execute os comandos na pasta do projeto.

| Tarefa | Comando |
|---|---|
| Ver se está rodando | `docker compose ps` |
| Acompanhar os registros | `docker compose logs -f app` |
| Reiniciar | `docker compose restart app` |
| Aplicar mudanças no `.env` | `docker compose up -d app` |
| Parar | `docker compose stop app` |
| Atualizar para a versão mais nova | `git pull && docker compose up -d --build app` |

Antes de reiniciar ou atualizar, confira se há download ou transcrição em andamento. `restart` não relê o `.env` nem aplica código novo.

### Onde ficam os arquivos

| Local | Conteúdo |
|---|---|
| `data/youtube_downloader.db` | Banco com títulos, pastas, categorias, trilhas e status |
| `downloads/audio/` | Áudios e suas transcrições |
| `downloads/videos/` | Vídeos e suas transcrições |
| `cookies/` | Cookies, se usados |
| `.env` | Configurações e chaves |

Não renomeie nem mova arquivos em `downloads/` manualmente: o banco deixaria de encontrá-los.

### Fazer backup

Pare o serviço, para que o banco e os arquivos fiquem coerentes entre si:

```bash
docker compose stop app
tar czf ~/backup-ytd-$(date +%F).tar.gz data downloads .env
docker compose start app
```

O arquivo pode ficar grande, conforme os seus downloads, e contém suas chaves: guarde-o em local seguro. Com armazenamento em S3, as mídias ficam no bucket e precisam de backup próprio.

### Restaurar

> Isto substitui os dados atuais. Se houver algo a preservar, faça um backup antes.

```bash
docker compose stop app
tar xzf ~/backup-ytd-AAAA-MM-DD.tar.gz
docker compose start app
```

---

## 13. Segurança

O sistema foi feito para uso pessoal, em um computador ou rede de confiança.

- **Não o exponha à internet como está.** O web client usa uma credencial padrão, que é pública no código. Quem alcançar a porta 8000 pode ver, baixar e excluir as suas mídias.
- **O acesso é só deste computador.** Com Docker, as portas publicadas (8000, 80 e 58080) aceitam apenas conexões locais. Para abri-las a outros aparelhos da rede, defina `APP_BIND=0.0.0.0` no `.env` e execute `docker compose up -d`, ciente do risco acima.
- **Sem Docker**, use `--host 127.0.0.1` ao iniciar o servidor. Com `0.0.0.0`, ele aceita conexões de toda a rede.
- **`AUTHORIZED_CLIENTS`** define pares `cliente:segredo` aceitos pela API. Quando preenchida, só eles valem. Para continuar usando o web client, inclua o par configurado em `web_client/js/app.js`. Como esse arquivo é entregue a qualquer visitante, o segredo dele não protege contra quem consegue abrir a página.
- **Nunca publique** `.env`, `cookies/`, `data/` ou os backups.

Baixe apenas conteúdo que você tem o direito de guardar, respeitando os direitos autorais e os termos de cada plataforma.

---

## 14. Solução de problemas

| Sintoma | O que verificar |
|---|---|
| Selo **Desconectado** ou "Erro de autenticação" | Veja se o serviço está rodando e se você abriu `http://localhost:8000` nesta máquina. Se usa `AUTHORIZED_CLIENTS`, inclua o par do web client |
| O serviço não inicia: "Invalid security configuration" | Preencha `SECRET_KEY` no `.env` e confira `AUTHORIZED_CLIENTS` |
| O serviço não inicia: "Invalid cookie configuration" | O arquivo de cookies não existe no caminho informado. No Docker, use `/app/cookies/...` |
| A página parece antiga depois de atualizar | Recarregue com `Ctrl+F5` |
| O download falha | Teste o endereço no navegador. Se o vídeo for restrito, configure os [cookies](#24-cookies-para-conteúdo-restrito); se já usa, exporte-os de novo, pois expiram |
| Baixou só um vídeo da playlist | O endereço tinha `watch?v=`. Use o formato `playlist?list=...` |
| A playlist é recusada | Ela tem mais de 500 itens. Aumente `MAX_PLAYLIST_ENTRIES` no `docker-compose.yml` |
| A transcrição falha logo no início | Confira `GROQ_API_KEY` no `.env` |
| A transcrição falha por limite | Aguarde e clique em **Tentar novamente**, ou envie lotes menores |
| O texto saiu em outro idioma ou confuso | Escolha o idioma falado na mídia e use **Transcrever novamente** |
| "Continuar assistindo" sumiu | O progresso é salvo por navegador. Veja se é o mesmo e se os dados do site foram limpos |
| Não consigo excluir uma pasta | Ela precisa estar vazia, sem itens nem subpastas |

Se o problema continuar, veja os detalhes em `docker compose logs --tail 100 app`.

---

## 15. Referências técnicas

- [README](../README.md): configuração completa, armazenamento e testes
- [API](API.md): todas as rotas; com o serviço no ar, há também uma versão interativa em <http://localhost:8000/docs>
- [Arquitetura](ARCHITECTURE.md)
- [Banco de dados](DATABASE.md)
- [Serviços](SERVICES.md)
