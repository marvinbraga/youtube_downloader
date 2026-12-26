/**
 * YouTube Downloader - Web Client
 * Frontend application for downloading and playing audio/video from YouTube
 */

$(document).ready(function() {
    // ========================================
    // Configuration
    // ========================================
    const API_BASE_URL = 'http://localhost:8000';
    const CLIENT_ID = 'your_client_id';
    const CLIENT_SECRET = 'your_client_secret';

    // ========================================
    // State
    // ========================================
    let authToken = null;
    let currentAudios = [];
    let currentVideos = [];
    let currentAudioId = null;
    let currentVideoId = null;
    let activeDownloads = new Map();
    let currentTranscription = null;
    let currentTranscriptionId = null;
    let currentTranscriptionType = null;  // 'audio' | 'video' (o mesmo id pode existir nos dois)
    let currentTranscriptionFileName = '';
    let currentTranscriptionMedia = [];
    let transcriptionSearchMode = 'title';
    let lastTranscriptionSearchTerm = '';
    let transcribedFilter = 'all'; // 'all' | 'yes' | 'no'

    // Folder state
    let currentFolders = [];
    let currentFolderId = null;  // null = root folder
    let folderPath = [];  // breadcrumb path
    let selectedItems = [];  // {id, type} - itens selecionados para mover em lote

    // Album player state
    let currentAlbums = [];
    let currentAlbum = null;
    let albumQueue = [];
    let queueIndex = -1;
    let albumRepeatMode = 'off'; // off | all | one
    let albumShuffle = false;
    let albumSeeking = false;
    /** Folder ids already auto-refreshed for missing track artists (session). */
    const refreshedArtistsFor = new Set();
    /** Album player volume 0–1; mute remembers last non-zero level. */
    let albumVolume = 1;
    let albumVolumeBeforeMute = 1;
    /**
     * O player é compartilhado pelas abas Áudio e Álbuns. A origem da fila é
     * fixada no momento do play para que aleatório/repetir/ordenação não troquem
     * a fila quando o usuário navega para outro álbum ou outra aba.
     *   { kind: 'album', album } | { kind: 'audios', tracks }
     */
    let playerQueueSource = null;
    /** Última lista renderizada na aba Áudio (respeita a busca ativa). */
    let renderedAudios = [];
    const PLAYER_SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];
    let playerSpeed = 1;

    // Video collection (kind=playlist) state — not Álbuns
    let currentCollection = null;
    // Pastas kind=playlist (inclui coleções ainda vazias)
    let videoCollectionFolders = [];
    let collectionOpenOnVideos = false;
    let pendingCollectionPlay = null;

    // ========================================
    // Theme Toggle
    // ========================================
    function initTheme() {
        const saved = localStorage.getItem('yd-theme');
        const theme = saved || (window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
        applyTheme(theme);
    }

    function applyTheme(theme) {
        document.documentElement.setAttribute('data-theme', theme);
        document.documentElement.setAttribute('data-bs-theme', theme);
        localStorage.setItem('yd-theme', theme);
        updateThemeToggleIcon(theme);
    }

    function updateThemeToggleIcon(theme) {
        const icon = $('#themeToggle .bi');
        if (theme === 'dark') {
            icon.removeClass('bi-sun-fill').addClass('bi-moon-fill');
        } else {
            icon.removeClass('bi-moon-fill').addClass('bi-sun-fill');
        }
    }

    $('#themeToggle').on('click', function() {
        const current = document.documentElement.getAttribute('data-theme');
        const next = current === 'dark' ? 'light' : 'dark';
        applyTheme(next);
    });

    // Listen for system theme changes
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function(e) {
        if (!localStorage.getItem('yd-theme')) {
            applyTheme(e.matches ? 'dark' : 'light');
        }
    });

    // ========================================
    // Bootstrap Components
    // ========================================
    const toastEl = document.getElementById('liveToast');
    const toast = new bootstrap.Toast(toastEl, { delay: 5000 });
    const loadingModal = new bootstrap.Modal(document.getElementById('loadingModal'));
    const transcriptionModal = new bootstrap.Modal(document.getElementById('transcriptionModal'));
    const folderModal = new bootstrap.Modal(document.getElementById('folderModal'));
    const moveItemModal = new bootstrap.Modal(document.getElementById('moveItemModal'));

    // ========================================
    // Utility Functions
    // ========================================
    function showToast(message, type = 'info') {
        const iconMap = {
            'success': 'bi-check-circle-fill text-success',
            'error': 'bi-exclamation-circle-fill text-danger',
            'warning': 'bi-exclamation-triangle-fill text-warning',
            'info': 'bi-info-circle-fill text-info'
        };

        const toastTypeClass = `toast--${type}`;

        // Remove previous type classes
        $(toastEl).removeClass('toast--success toast--error toast--warning toast--info').addClass(toastTypeClass);

        $('#toastIcon').attr('class', `bi ${iconMap[type]} me-2`);
        $('#toastTitle').text(type === 'error' ? 'Erro' : type === 'success' ? 'Sucesso' : type === 'warning' ? 'Atenção' : 'Informação');
        $('#toastBody').text(message);
        toast.show();
    }

    function showLoading(message = 'Processando...') {
        $('#loadingModalText').text(message);
        loadingModal.show();
    }

    function hideLoading() {
        try {
            loadingModal.hide();
        } catch (e) {
            console.error('Error hiding modal:', e);
        }
        // Limpeza imediata
        cleanupModals();
        // Limpeza adicional após delay para garantir
        setTimeout(cleanupModals, 100);
        setTimeout(cleanupModals, 300);
    }

    function cleanupModals() {
        // Limpar o modal de loading
        const modalEl = document.getElementById('loadingModal');
        if (modalEl) {
            modalEl.classList.remove('show');
            modalEl.style.display = 'none';
            modalEl.setAttribute('aria-hidden', 'true');
            modalEl.removeAttribute('aria-modal');
            modalEl.removeAttribute('role');
        }
        // Remover TODOS os backdrops (pode haver múltiplos)
        document.querySelectorAll('.modal-backdrop').forEach(backdrop => {
            backdrop.remove();
        });
        // Limpar estilos do body
        document.body.classList.remove('modal-open');
        document.body.style.removeProperty('padding-right');
        document.body.style.removeProperty('overflow');
    }

    function formatFileSize(bytes) {
        if (!bytes || bytes === 0) return '0 B';
        const sizes = ['B', 'KB', 'MB', 'GB'];
        const i = Math.floor(Math.log(bytes) / Math.log(1024));
        return (bytes / Math.pow(1024, i)).toFixed(2) + ' ' + sizes[i];
    }

    function escapeHtml(text) {
        if (text === null || text === undefined) return '';
        return String(text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');
    }

    // Só http(s) absoluto; aspas, parênteses e barra invertida codificados para
    // caber em url("...").
    function safeImageUrl(url) {
        try {
            const parsed = new URL(String(url || ''));
            if (!/^https?:$/.test(parsed.protocol)) return null;
            return parsed.href.replace(/["'()\\]/g, c => `%${c.charCodeAt(0).toString(16).toUpperCase()}`);
        } catch (_) {
            return null;
        }
    }

    function youtubeThumbUrl(youtubeId) {
        return `https://i.ytimg.com/vi/${encodeURIComponent(youtubeId)}/hqdefault.jpg`;
    }

    function folderIconClass(icon) {
        return /^[a-z0-9-]+$/i.test(icon || '') ? icon : 'folder2';
    }

    function folderIconColor(color) {
        return /^#[0-9a-f]{6}$/i.test(color || '') ? color : 'var(--yd-warning)';
    }

    function copyPathToClipboard(path) {
        if (!path) {
            showToast('Caminho indisponível', 'warning');
            return;
        }
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(path).then(() => {
                showToast('Caminho copiado', 'success');
            }).catch(() => {
                showToast('Falha ao copiar caminho', 'error');
            });
        } else {
            const ta = document.createElement('textarea');
            ta.value = path;
            ta.style.position = 'fixed';
            ta.style.opacity = '0';
            document.body.appendChild(ta);
            ta.select();
            try {
                document.execCommand('copy');
                showToast('Caminho copiado', 'success');
            } catch (_) {
                showToast('Falha ao copiar caminho', 'error');
            }
            document.body.removeChild(ta);
        }
    }

    function formatDate(dateString) {
        if (!dateString) return '-';
        const date = new Date(dateString);
        return date.toLocaleDateString('pt-BR') + ' ' + date.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
    }

    function formatDuration(seconds) {
        if (!seconds) return '-';
        const hrs = Math.floor(seconds / 3600);
        const mins = Math.floor((seconds % 3600) / 60);
        const secs = Math.floor(seconds % 60);
        if (hrs > 0) {
            return `${hrs}:${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
        }
        return `${mins}:${secs.toString().padStart(2, '0')}`;
    }

    function getAuthHeaders() {
        return {
            'Authorization': `Bearer ${authToken}`,
            'Content-Type': 'application/json'
        };
    }

    function validateVideoUrl(url) {
        if (!url) return false;
        return (
            url.includes('youtube.com/') ||
            url.includes('youtu.be/') ||
            url.includes('instagram.com/')
        );
    }

    // Backward-compat alias — remove in a future cleanup pass.
    function validateYouTubeUrl(url) {
        return validateVideoUrl(url);
    }

    // ========================================
    // Authentication
    // ========================================
    // O token vale 30 min: renova aos 25, com um único timer e uma única
    // requisição em voo (várias respostas 401 simultâneas não multiplicam).
    const TOKEN_REFRESH_MS = 25 * 60 * 1000;
    let tokenRefreshTimer = null;
    let tokenRequest = null;

    function requestToken() {
        if (tokenRequest) return tokenRequest;
        tokenRequest = (async () => {
            try {
                const response = await $.ajax({
                    url: `${API_BASE_URL}/auth/token`,
                    method: 'POST',
                    contentType: 'application/json',
                    data: JSON.stringify({
                        client_id: CLIENT_ID,
                        client_secret: CLIENT_SECRET
                    })
                });
                authToken = response.access_token;
                updateAuthStatus(true);
                clearTimeout(tokenRefreshTimer);
                tokenRefreshTimer = setTimeout(() => {
                    requestToken().catch(error => console.error('Token refresh error:', error));
                }, TOKEN_REFRESH_MS);
                return authToken;
            } finally {
                tokenRequest = null;
            }
        })();
        return tokenRequest;
    }

    async function authenticate() {
        try {
            console.log('Authenticating...');
            await requestToken();
            console.log('Authentication successful');

            // Load initial data
            loadAudioList();
            loadVideoList();
            loadAlbums();
            loadCategoryData();

        } catch (error) {
            console.error('Authentication error:', error);
            updateAuthStatus(false);
            showToast('Erro de autenticação. Verifique se o servidor está rodando.', 'error');
        }
    }

    function updateAuthStatus(connected) {
        const badge = $('#authBadge');
        const status = $('#authStatus');

        if (connected) {
            badge.removeClass('bg-danger').addClass('bg-success');
            status.text('Conectado');
        } else {
            badge.removeClass('bg-success').addClass('bg-danger');
            status.text('Desconectado');
        }
    }

    // ========================================
    // Play Count (mais ouvidos / mais assistidos)
    // ========================================
    // Uma reprodução conta quando a pessoa ouviu/assistiu pelo menos
    // PLAY_COUNT_MIN_SECONDS, ou metade da mídia se ela for mais curta.
    // O tempo é acumulado a partir do avanço real do currentTime: pular
    // com a barra de busca não soma tempo.
    const PLAY_COUNT_MIN_SECONDS = 30;
    // timeupdate dispara a cada ~250 ms; deltas maiores indicam busca.
    const PLAY_COUNT_MAX_TICK_SECONDS = 2.5;

    function createPlayTracker(onCounted) {
        let itemId = null;
        let listened = 0;
        let lastTime = null;
        let counted = false;

        return {
            start(id) {
                itemId = id || null;
                listened = 0;
                lastTime = null;
                counted = false;
            },
            tick(media) {
                if (!itemId || !media) return;
                const cur = media.currentTime || 0;
                const dur = media.duration;
                const prev = lastTime;
                lastTime = cur;
                if (prev == null) return;

                // Repetir faixa (loop nativo) volta ao início: nova reprodução.
                if (counted && Number.isFinite(dur) && dur > 0
                    && prev >= dur - 1.5 && cur < prev - 1) {
                    listened = 0;
                    counted = false;
                    return;
                }
                if (counted || media.paused) return;

                const delta = cur - prev;
                if (delta > 0 && delta <= PLAY_COUNT_MAX_TICK_SECONDS) {
                    listened += delta;
                }
                const threshold = Number.isFinite(dur) && dur > 0
                    ? Math.min(PLAY_COUNT_MIN_SECONDS, dur * 0.5)
                    : PLAY_COUNT_MIN_SECONDS;
                if (listened >= threshold) {
                    counted = true;
                    onCounted(itemId);
                }
            },
        };
    }

    const audioPlayTracker = createPlayTracker(id => reportPlay('audio', id));
    const videoPlayTracker = createPlayTracker(id => reportPlay('video', id));

    async function reportPlay(kind, id) {
        if (!authToken || !id) return;
        try {
            const data = await $.ajax({
                url: `${API_BASE_URL}/${kind}/${encodeURIComponent(id)}/played`,
                method: 'POST',
                headers: getAuthHeaders(),
            });
            applyPlayStats(kind, id, data || {});
        } catch (error) {
            // Contagem é secundária: nunca interrompe a reprodução.
            console.warn(`Could not register ${kind} play:`, error);
        }
    }

    /** Atualiza a contagem nas listas em memória e no DOM, sem re-renderizar. */
    function applyPlayStats(kind, id, data) {
        const count = Number(data.play_count);
        if (!Number.isFinite(count)) return;
        const ids = new Set([id, data.id].filter(Boolean));
        const lists = kind === 'audio'
            ? [
                currentAudios,
                renderedAudios,
                currentAlbum && currentAlbum.tracks,
                albumQueue,
                playerQueueSource && playerQueueSource.tracks,
                playerQueueSource && playerQueueSource.album && playerQueueSource.album.tracks,
            ]
            : [currentVideos, currentCollection && currentCollection.videos];
        lists.forEach(list => {
            (list || []).forEach(item => {
                if (item && ids.has(item.id)) {
                    item.play_count = count;
                    item.last_played_at = data.last_played_at || null;
                }
            });
        });
        ids.forEach(itemId => {
            // Filtra pelo tipo: o mesmo youtube_id pode existir como áudio e como vídeo.
            $(`[data-play-kind="${kind}"][data-play-count-for="${CSS.escape(String(itemId))}"]`).each(function() {
                $(this).prop('hidden', count <= 0)
                    .attr('title', playCountTitle(kind, count))
                    .find('.yd-play-count__n').text(count);
            });
        });
    }

    function playCountTitle(kind, count) {
        const verb = kind === 'video' ? 'Assistido' : 'Ouvido';
        return `${verb} ${count} ${count === 1 ? 'vez' : 'vezes'}`;
    }

    /** Selo com a contagem; fica oculto (mas presente) enquanto for zero. */
    function playCountBadge(kind, item, extraClass = '') {
        const count = Number(item && item.play_count) || 0;
        const id = escapeHtml(String((item && item.id) || ''));
        return `<span class="yd-play-count ${extraClass}" data-play-kind="${kind}" data-play-count-for="${id}" title="${playCountTitle(kind, count)}" ${count > 0 ? '' : 'hidden'}><i class="bi bi-play-circle me-1"></i><span class="yd-play-count__n">${count}</span></span>`;
    }

    function comparePlayStats(a, b, mode) {
        if (mode === 'plays-desc') {
            const ac = Number(a && a.play_count) || 0;
            const bc = Number(b && b.play_count) || 0;
            if (ac !== bc) return bc - ac;
        }
        // 'recent-desc', e desempate de 'plays-desc': tocado mais recentemente primeiro.
        const at = Date.parse(a && a.last_played_at);
        const bt = Date.parse(b && b.last_played_at);
        const aOk = Number.isFinite(at);
        const bOk = Number.isFinite(bt);
        if (aOk && bOk && at !== bt) return bt - at;
        if (aOk !== bOk) return aOk ? -1 : 1;
        return 0;
    }

    // Ordenação das listas das abas Áudio e Vídeo.
    const AUDIO_SORT_KEY = 'yd-audio-sort';
    const VIDEO_SORT_KEY = 'yd-video-sort';
    const LIST_SORTS = new Set(['default', 'plays-desc', 'recent-desc', 'title-asc', 'size-desc']);

    function listSortMode(selectId) {
        const el = document.getElementById(selectId);
        return el && LIST_SORTS.has(el.value) ? el.value : 'default';
    }

    function restoreListSort(selectId, storageKey) {
        const el = document.getElementById(selectId);
        if (!el) return;
        let stored = null;
        try {
            stored = localStorage.getItem(storageKey);
        } catch (e) {
            stored = null;
        }
        if (stored && LIST_SORTS.has(stored)) el.value = stored;
    }

    function persistListSort(storageKey, mode) {
        if (!LIST_SORTS.has(mode)) return;
        try {
            localStorage.setItem(storageKey, mode);
        } catch (e) {
            /* storage unavailable */
        }
    }

    /** 'default' mantém a ordem do servidor (modificação mais recente primeiro). */
    function sortMediaList(items, mode) {
        const list = (items || []).slice();
        if (mode === 'default' || !LIST_SORTS.has(mode)) return list;
        return list.sort((a, b) => compareAlbumTracks(a, b, mode));
    }

    // ========================================
    // Progresso de vídeo (retomar de onde parou) e episódios
    // ========================================
    // Guardado no localStorage do navegador: { [videoId]: { t, d, done, at } }.
    const VIDEO_PROGRESS_KEY = 'yd-video-progress';
    const VIDEO_PROGRESS_MAX_ENTRIES = 300;
    const VIDEO_PROGRESS_SAVE_EVERY = 5;      // segundos de mídia entre gravações
    const VIDEO_RESUME_MIN_SECONDS = 10;      // abaixo disso, começa do início
    const VIDEO_DONE_RATIO = 0.95;            // ≥95% = assistido
    const VIDEO_DONE_REMAINING_SECONDS = 30;  // ou faltando menos de 30 s
    const NEXT_EPISODE_DELAY_SECONDS = 5;
    const CONTINUE_WATCHING_LIMIT = 4;

    let currentVideo = null;
    let lastProgressSavedAt = 0;
    let pendingVideoSeek = 0;          // aplicado no próximo loadedmetadata
    let announceVideoResume = false;
    let nextEpisodeTimer = null;

    function readVideoProgressMap() {
        try {
            const parsed = JSON.parse(localStorage.getItem(VIDEO_PROGRESS_KEY) || '{}');
            return parsed && typeof parsed === 'object' ? parsed : {};
        } catch (e) {
            return {};
        }
    }

    let videoProgress = readVideoProgressMap();

    function getVideoProgress(id) {
        return (id && videoProgress[id]) || null;
    }

    function writeVideoProgress(id, entry) {
        if (!id) return;
        videoProgress[id] = entry;
        const ids = Object.keys(videoProgress);
        if (ids.length > VIDEO_PROGRESS_MAX_ENTRIES) {
            ids.sort((a, b) => (videoProgress[a].at || 0) - (videoProgress[b].at || 0))
                .slice(0, ids.length - VIDEO_PROGRESS_MAX_ENTRIES)
                .forEach((old) => { delete videoProgress[old]; });
        }
        try {
            localStorage.setItem(VIDEO_PROGRESS_KEY, JSON.stringify(videoProgress));
        } catch (e) {
            /* storage unavailable */
        }
        updateWatchProgressBadges(id);
    }

    function saveCurrentVideoProgress(media, { ended = false } = {}) {
        if (!currentVideo || !media) return;
        // Trocar o src dispara 'pause' (assíncrono) com a mídia nova ainda sem
        // metadados e em 0 s: gravar aí apagaria o ponto de retomada.
        if (!ended && (media.readyState < 1 || !(media.currentTime > 0))) return;
        const t = media.currentTime || 0;
        const d = Number.isFinite(media.duration) && media.duration > 0
            ? media.duration
            : (Number(currentVideo.duration) || 0);
        const done = ended || (d > 0 && (t / d >= VIDEO_DONE_RATIO || d - t <= VIDEO_DONE_REMAINING_SECONDS));
        const prev = getVideoProgress(currentVideo.id);
        // Rever um episódio já assistido não o "desmarca" até passar do início.
        if (prev && prev.done && !done && t < VIDEO_RESUME_MIN_SECONDS) return;
        writeVideoProgress(currentVideo.id, {
            t: done ? 0 : Math.floor(t),
            d: Math.floor(d),
            done,
            at: Date.now(),
        });
        lastProgressSavedAt = t;
    }

    function onVideoProgressTick(media) {
        if (!currentVideo || media.paused || media.seeking) return;
        const t = media.currentTime || 0;
        if (Math.abs(t - lastProgressSavedAt) >= VIDEO_PROGRESS_SAVE_EVERY) {
            saveCurrentVideoProgress(media);
        }
    }

    /** Ponto de retomada, ou 0 quando deve começar do início. */
    function videoResumePosition(video, duration) {
        const p = getVideoProgress(video && video.id);
        if (!p || p.done || !(p.t >= VIDEO_RESUME_MIN_SECONDS)) return 0;
        const d = Number.isFinite(duration) && duration > 0 ? duration : p.d;
        if (d && d - p.t <= VIDEO_DONE_REMAINING_SECONDS) return 0;
        return p.t;
    }

    function watchProgressHtml(video) {
        const id = escapeHtml(String((video && video.id) || ''));
        return `<span class="yd-watch-progress" data-watch-for="${id}">${watchProgressInner(video)}</span>`;
    }

    function watchProgressInner(video) {
        const p = getVideoProgress(video && video.id);
        if (!p) return '';
        if (p.done) {
            return '<i class="bi bi-check-circle-fill me-1"></i>Assistido';
        }
        if (p.t >= VIDEO_RESUME_MIN_SECONDS && p.d > 0) {
            const pct = Math.min(99, Math.max(1, Math.round((p.t / p.d) * 100)));
            return `<span class="yd-watch-progress__bar" aria-hidden="true"><span style="width:${pct}%"></span></span>${pct}%`;
        }
        return '';
    }

    function updateWatchProgressBadges(id) {
        $(`[data-watch-for="${CSS.escape(String(id))}"]`).html(watchProgressInner({ id }));
    }

    /** Episódios da coleção aberta que contém o vídeo atual, na ordem exibida. */
    function currentEpisodeList() {
        if (!currentVideo || !currentCollection) return [];
        const list = currentCollection.videos || [];
        return list.some((v) => v.id === currentVideo.id) ? list : [];
    }

    function adjacentEpisode(step) {
        const list = currentEpisodeList();
        const i = list.findIndex((v) => v.id === currentVideo.id);
        if (i < 0) return null;
        const rest = step > 0 ? list.slice(i + 1) : list.slice(0, i).reverse();
        return rest.find((v) => v.download_status === 'ready') || null;
    }

    function syncEpisodeNav() {
        const inCollection = currentEpisodeList().length > 0;
        $('#videoEpisodeNav').prop('hidden', !inCollection);
        $('#prevEpisodeBtn').prop('disabled', !adjacentEpisode(-1));
        $('#nextEpisodeBtn').prop('disabled', !adjacentEpisode(1));
    }

    function cancelNextEpisode() {
        if (nextEpisodeTimer) {
            clearInterval(nextEpisodeTimer);
            nextEpisodeTimer = null;
        }
        $('#nextEpisodeNotice').prop('hidden', true);
    }

    function scheduleNextEpisode() {
        cancelNextEpisode();
        const next = adjacentEpisode(1);
        if (!next) return;
        let remaining = NEXT_EPISODE_DELAY_SECONDS;
        const label = next.title || next.name || 'próximo episódio';
        const render = () => $('#nextEpisodeText').text(`Próximo em ${remaining}s: ${label}`);
        render();
        $('#nextEpisodeNotice').prop('hidden', false);
        nextEpisodeTimer = setInterval(() => {
            remaining -= 1;
            if (remaining <= 0) {
                cancelNextEpisode();
                playVideo(next);
                return;
            }
            render();
        }, 1000);
    }

    function renderContinueWatching(videos) {
        const $section = $('#videoContinueSection');
        const $grid = $('#videoContinueGrid');
        $grid.empty();
        const byId = new Map((videos || []).map((v) => [v.id, v]));
        const items = Object.entries(videoProgress)
            .filter(([id, p]) => p && !p.done && p.t >= VIDEO_RESUME_MIN_SECONDS && byId.has(id)
                && byId.get(id).download_status === 'ready')
            .sort((a, b) => (b[1].at || 0) - (a[1].at || 0))
            .slice(0, CONTINUE_WATCHING_LIMIT)
            .map(([id]) => byId.get(id));
        if (!items.length) {
            $section.addClass('d-none');
            return;
        }
        $section.removeClass('d-none');
        items.forEach((video) => {
            const p = getVideoProgress(video.id);
            const title = video.title || video.name || '';
            const where = video.folder_kind === 'playlist' && video.folder_name
                ? `${escapeHtml(video.folder_name)} · `
                : '';
            const card = $(`
                <button type="button" class="yd-continue-card" title="${escapeHtml(title)}">
                    <span class="yd-continue-card__title">${escapeHtml(title)}</span>
                    <span class="yd-continue-card__meta">${where}parou em ${formatDuration(p.t)} de ${formatDuration(p.d)}</span>
                    ${watchProgressHtml(video)}
                </button>
            `);
            card.on('click', () => {
                if (video.folder_kind === 'playlist' && video.folder_id) {
                    openCollectionById(video.folder_id, { mount: 'videos', playVideoId: video.id });
                } else {
                    playVideo(video);
                }
            });
            $grid.append(card);
        });
    }

    const MOST_PLAYED_LIMIT = 20;

    async function openMostPlayedModal(kind) {
        if (!authToken) {
            await authenticate();
            return;
        }
        const tabId = kind === 'video' ? 'mostPlayedVideosTab' : 'mostPlayedAudiosTab';
        bootstrap.Tab.getOrCreateInstance(document.getElementById(tabId)).show();
        const loadingHtml = `
            <div class="yd-empty-state">
                <div class="spinner-border text-danger mb-3" role="status">
                    <span class="visually-hidden">Carregando...</span>
                </div>
            </div>`;
        $('#mostPlayedAudiosList, #mostPlayedVideosList').html(loadingHtml);
        bootstrap.Modal.getOrCreateInstance(document.getElementById('mostPlayedModal')).show();

        try {
            const data = await $.ajax({
                url: `${API_BASE_URL}/stats/most-played?limit=${MOST_PLAYED_LIMIT}`,
                method: 'GET',
                headers: getAuthHeaders(),
            });
            renderMostPlayedList($('#mostPlayedAudiosList'), 'audio', (data && data.audios) || []);
            renderMostPlayedList($('#mostPlayedVideosList'), 'video', (data && data.videos) || []);
        } catch (error) {
            console.error('Error loading most played:', error);
            if (error.status === 401) {
                authenticate();
                return;
            }
            const errorHtml = `
                <div class="yd-empty-state">
                    <i class="bi bi-exclamation-triangle yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Não foi possível carregar</p>
                </div>`;
            $('#mostPlayedAudiosList, #mostPlayedVideosList').html(errorHtml);
        }
    }

    function renderMostPlayedList(container, kind, items) {
        container.empty();
        if (!items.length) {
            const what = kind === 'video' ? 'vídeo foi assistido' : 'áudio foi ouvido';
            container.html(`
                <div class="yd-empty-state">
                    <i class="bi bi-bar-chart-line yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Nenhum ${what} ainda</p>
                    <p class="yd-empty-state__desc">Conta a partir de ${PLAY_COUNT_MIN_SECONDS} segundos de reprodução.</p>
                </div>`);
            return;
        }
        items.forEach((item, index) => {
            const count = Number(item.play_count) || 0;
            const title = item.title || item.name || '';
            const subtitle = kind === 'video' ? (item.folder_name || '') : (item.artist || '');
            const ready = item.download_status === 'ready';
            const row = $(`
                <button type="button" class="list-group-item list-group-item-action yd-most-played-item" ${ready ? '' : 'disabled'}>
                    <span class="yd-most-played-item__rank">${index + 1}</span>
                    <span class="yd-most-played-item__meta">
                        <span class="yd-most-played-item__title text-truncate" title="${escapeHtml(title)}">${escapeHtml(title)}</span>
                        <span class="yd-most-played-item__sub text-truncate">
                            ${subtitle ? `${escapeHtml(subtitle)} · ` : ''}última vez em ${escapeHtml(formatDate(item.last_played_at))}
                        </span>
                    </span>
                    <span class="yd-most-played-item__count" title="${playCountTitle(kind, count)}">
                        <i class="bi bi-play-circle me-1"></i>${count}
                    </span>
                </button>
            `);
            if (ready) {
                row.on('click', () => {
                    bootstrap.Modal.getOrCreateInstance(document.getElementById('mostPlayedModal')).hide();
                    if (kind === 'video') {
                        switchToVideosTab();
                        playVideo(item);
                    } else {
                        playAudio(item);
                    }
                });
            }
            container.append(row);
        });
    }

    // ========================================
    // Audio Functions
    // ========================================
    function excludeAlbumTracks(audios, albums) {
        const albumIds = new Set((albums || []).map(album => album.id));
        return (audios || []).filter(audio => !audio.folder_id || !albumIds.has(audio.folder_id));
    }

    async function loadAudioList() {
        if (!authToken) {
            await authenticate();
            return;
        }

        try {
            const [response, albums] = await Promise.all([
                $.ajax({
                    url: `${API_BASE_URL}/audio/list`,
                    method: 'GET',
                    headers: getAuthHeaders()
                }),
                $.ajax({
                    url: `${API_BASE_URL}/albums`,
                    method: 'GET',
                    headers: getAuthHeaders()
                }).catch(error => {
                    if (error.status === 401) {
                        throw error;
                    }
                    console.warn('Could not load albums to filter audio list:', error);
                    return [];
                })
            ]);

            currentAudios = excludeAlbumTracks(response.audio_files || [], albums);
            filterList(currentAudios, $('#searchAudioInput').val() || '', renderAudioList);

        } catch (error) {
            console.error('Error loading audios:', error);
            if (error.status === 401) {
                authenticate();
            } else {
                renderAudioList([]);
                showToast('Erro ao carregar lista de áudios', 'error');
            }
        }
    }

    function renderAudioList(audios, searchTerm = '') {
        const container = $('#audioList');
        container.empty();
        const categoryFilter = $('#audioCategoryFilter').val() || '';
        audios = applyCategoryFilter('audio', audios, categoryFilter);
        audios = sortMediaList(audios, listSortMode('audioSort'));
        renderedAudios = audios;

        if (audios.length === 0) {
            if (categoryFilter && !searchTerm) {
                container.html(categoryFilterEmptyHtml('áudio', categoryFilter, '#audioCategoryFilter'));
                return;
            }
            if (searchTerm) {
                container.html(`
                    <div class="yd-empty-state">
                        <i class="bi bi-search yd-empty-state__icon"></i>
                        <p class="yd-empty-state__title">Nenhum resultado para "${escapeHtml(searchTerm)}"</p>
                        <p class="yd-empty-state__desc">Tente outra palavra ou limpe a busca.</p>
                        <button type="button" class="btn btn-sm btn-outline-secondary mt-2" data-clear-target="#searchAudioInput">
                            <i class="bi bi-x-lg me-1"></i>Limpar busca
                        </button>
                    </div>
                `);
                container.find('[data-clear-target]').on('click', () => {
                    $('#searchAudioInput').val('').trigger('input');
                });
                return;
            }
            container.html(`
                <div class="yd-empty-state">
                    <i class="bi bi-music-note-beamed yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Nenhum áudio encontrado</p>
                    <p class="yd-empty-state__desc">Faça o download de um áudio na aba Download</p>
                </div>
            `);
            return;
        }

        audios.forEach(audio => {
            const isActive = audio.id === currentAudioId;
            const statusBadge = getStatusBadge(audio.download_status, audio.id);

            const item = $(`
                <a href="#" class="yd-media-item ${isActive ? 'active' : ''}"
                   data-id="${escapeHtml(audio.id)}">
                    <div class="d-flex w-100 align-items-center">
                        <div class="me-3">
                            <div class="yd-media-thumb yd-media-thumb--audio">
                                <i class="bi bi-music-note-beamed"></i>
                            </div>
                        </div>
                        <div class="flex-grow-1 min-width-0">
                            <h6 class="yd-media-title text-truncate">${highlightText(audio.title || audio.name, searchTerm)}</h6>
                            <div class="yd-media-meta">
                                <span class="me-3"><i class="bi bi-hdd me-1"></i>${formatFileSize(audio.filesize)}</span>
                                <span class="me-3"><i class="bi bi-calendar me-1"></i>${formatDate(audio.modified_date)}</span>
                                ${playCountBadge('audio', audio)}
                            </div>
                            ${mediaCategoryChipsHtml('audio', audio.id)}
                            <div class="yd-media-path text-truncate font-monospace mt-1" title="${escapeHtml(audio.path || '')}">
                                <i class="bi bi-folder2-open me-1"></i><span class="yd-media-path__text">${escapeHtml(audio.path || '(sem caminho registrado)')}</span>
                                ${audio.path ? `<button type="button" class="btn btn-link p-0 ms-1 align-baseline copy-path-btn" data-path="${escapeHtml(audio.path)}" title="Copiar caminho"><i class="bi bi-clipboard"></i></button>` : ''}
                            </div>
                        </div>
                        <div class="ms-2 yd-action-group">
                            ${statusBadge}
                            <button class="btn btn-sm btn-danger yd-action-btn play-audio-btn" data-id="${escapeHtml(audio.id)}" title="Reproduzir">
                                <i class="bi bi-play-fill"></i>
                            </button>
                            ${mediaLibraryButtonsHtml()}
                            <button class="btn btn-sm btn-outline-danger yd-action-btn delete-audio-btn" data-id="${escapeHtml(audio.id)}" title="Excluir">
                                <i class="bi bi-trash"></i>
                            </button>
                        </div>
                    </div>
                </a>
            `);

            item.find('.play-audio-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                playAudio(audio);
            });

            item.find('.delete-audio-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                confirmDeleteAudio(audio);
            });
            bindMediaLibraryButtons(item, 'audio', audio);

            item.find('.copy-path-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                copyPathToClipboard(audio.path);
            });

            item.on('click', (e) => {
                e.preventDefault();
                playAudio(audio);
            });

            container.append(item);
        });
    }

    /**
     * Toca um áudio no player compartilhado (o mesmo de Álbuns), usando a lista
     * exibida na aba Áudio como fila. Chamado também por Pastas e Transcrições,
     * quando o item pode não estar na lista (ainda carregando, ou filtrado):
     * nesse caso a fila tem só esse item.
     */
    function playAudio(audio) {
        if (!audio || !audio.id) return;
        const inList = renderedAudios.some(t => t.id === audio.id);
        playerQueueSource = {
            kind: 'audios',
            tracks: inList ? renderedAudios.slice() : [audio],
        };
        if (!buildAlbumQueue(audio.id)) {
            showToast('Áudio ainda não está pronto', 'warning');
            return;
        }
        playAlbumAtIndex(queueIndex);
    }

    // ========================================
    // Video Functions
    // ========================================
    async function loadVideoList() {
        if (!authToken) {
            await authenticate();
            return;
        }

        try {
            const [response, folders] = await Promise.all([
                $.ajax({
                    url: `${API_BASE_URL}/video/list-downloads`,
                    method: 'GET',
                    headers: getAuthHeaders()
                }),
                // Coleções vazias não aparecem na lista de vídeos; uma falha
                // aqui não deve impedir a lista de carregar.
                $.ajax({
                    url: `${API_BASE_URL}/folders?tree=false`,
                    method: 'GET',
                    headers: getAuthHeaders()
                }).then((data) => data, () => null),
            ]);

            if (Array.isArray(folders)) {
                videoCollectionFolders = folders.filter((f) => f && f.kind === 'playlist');
            }
            currentVideos = response.videos || [];
            const searchTerm = $('#searchVideoInput').val() || '';
            renderVideoList(currentVideos, searchTerm);
            if (collectionOpenOnVideos && currentCollection && currentCollection.folder) {
                refreshOpenCollectionEpisodes();
            }

        } catch (error) {
            console.error('Error loading videos:', error);
            if (error.status === 401) {
                authenticate();
            } else {
                renderVideoList([]);
            }
        }
    }

    function videoMatchesSearch(video, term) {
        if (!term) return true;
        const needle = term.toLowerCase();
        for (const field of SEARCH_FIELDS) {
            const value = video[field];
            if (typeof value === 'string' && value.toLowerCase().includes(needle)) {
                return true;
            }
        }
        return false;
    }

    function partitionVideos(videos) {
        const collections = new Map();
        const avulsos = [];
        (videos || []).forEach((video) => {
            if (video.folder_kind === 'playlist' && video.folder_id) {
                if (!collections.has(video.folder_id)) {
                    collections.set(video.folder_id, {
                        id: video.folder_id,
                        name: video.folder_name || 'Coleção',
                        cover_url: video.folder_cover_url || null,
                        videos: [],
                    });
                }
                const group = collections.get(video.folder_id);
                if (!group.cover_url && video.folder_cover_url) {
                    group.cover_url = video.folder_cover_url;
                }
                group.videos.push(video);
            } else {
                avulsos.push(video);
            }
        });
        return { collections: Array.from(collections.values()), avulsos };
    }

    function collectionCoverUrl(folder, videos) {
        const own = safeImageUrl(folder && folder.cover_url);
        if (own) return own;
        const list = videos || [];
        const first = list.find((v) => v.youtube_id) || list[0];
        if (first && first.youtube_id) {
            return youtubeThumbUrl(first.youtube_id);
        }
        return null;
    }

    function setCollectionCover($el, url, title) {
        const label = `Capa da coleção ${title || ''}`.trim();
        if (url) {
            $el.css('background-image', `url("${url}")`)
                .empty()
                .attr({ role: 'img', 'aria-label': label });
        } else {
            $el.css('background-image', 'none')
                .html('<i class="bi bi-collection-play" aria-hidden="true"></i>')
                .removeAttr('role')
                .attr('aria-label', label);
        }
    }

    function videoCountLabel(n) {
        return n === 1 ? '1 vídeo' : `${n} vídeos`;
    }

    function renderVideoList(videos, searchTerm = '') {
        const term = (searchTerm || '').trim();
        const categoryFilter = $('#videoCategoryFilter').val() || '';
        videos = applyCategoryFilter('video', videos, categoryFilter);
        const { collections, avulsos } = partitionVideos(videos);
        if (!categoryFilter) {
            const present = new Set(collections.map((c) => c.id));
            videoCollectionFolders.forEach((folder) => {
                if (present.has(folder.id)) return;
                collections.push({
                    id: folder.id,
                    name: folder.name || 'Coleção',
                    cover_url: folder.cover_url || null,
                    videos: [],
                });
            });
        }
        let shownCollections = collections;
        let shownAvulsos = avulsos;

        if (term) {
            const needle = term.toLowerCase();
            shownCollections = collections.filter((c) =>
                (c.name || '').toLowerCase().includes(needle) ||
                c.videos.some((v) => videoMatchesSearch(v, term))
            );
            shownAvulsos = avulsos.filter((v) => videoMatchesSearch(v, term));
        }

        if (term || categoryFilter) {
            $('#videoContinueSection').addClass('d-none');
        } else {
            renderContinueWatching(videos);
        }

        const $collectionsSection = $('#videoCollectionsSection');
        const $grid = $('#videoCollectionGrid');
        const $avulsosSection = $('#videoAvulsosSection');
        const $avulsosHeading = $('#videoAvulsosHeading');
        const container = $('#videoList');
        $grid.empty();
        container.empty();

        const hasCollections = shownCollections.length > 0;
        const hasAvulsos = shownAvulsos.length > 0;

        if (!hasCollections && !hasAvulsos) {
            $collectionsSection.addClass('d-none');
            $avulsosHeading.addClass('d-none');
            $avulsosSection.removeClass('d-none');
            if (categoryFilter && !term) {
                container.html(categoryFilterEmptyHtml('vídeo', categoryFilter, '#videoCategoryFilter'));
            } else if (term) {
                container.html(`
                    <div class="yd-empty-state">
                        <i class="bi bi-search yd-empty-state__icon"></i>
                        <p class="yd-empty-state__title">Nenhum resultado para "${escapeHtml(term)}"</p>
                        <p class="yd-empty-state__desc">Tente outra palavra ou limpe a busca.</p>
                        <button type="button" class="btn btn-sm btn-outline-secondary mt-2" data-clear-target="#searchVideoInput">
                            <i class="bi bi-x-lg me-1"></i>Limpar busca
                        </button>
                    </div>
                `);
                container.find('[data-clear-target]').on('click', () => {
                    $('#searchVideoInput').val('').trigger('input');
                });
            } else {
                container.html(`
                    <div class="yd-empty-state">
                        <i class="bi bi-camera-video yd-empty-state__icon"></i>
                        <p class="yd-empty-state__title">Nenhum vídeo encontrado</p>
                        <p class="yd-empty-state__desc">Faça o download de um vídeo na aba Download</p>
                    </div>
                `);
            }
            return;
        }

        if (hasCollections) {
            $collectionsSection.removeClass('d-none');
            shownCollections.forEach((col) => {
                const n = col.videos.length;
                const titleHtml = term
                    ? highlightText(col.name || '', term)
                    : escapeHtml(col.name || '');
                const cover = collectionCoverUrl(
                    { cover_url: col.cover_url },
                    col.videos
                );
                const card = $(`
                    <button type="button" class="yd-collection-card"
                            data-id="${escapeHtml(col.id)}"
                            aria-label="Coleção ${escapeHtml(col.name || '')}, ${n ? videoCountLabel(n) : 'vazia'}">
                        <div class="yd-collection-cover yd-collection-cover--card"></div>
                        <p class="yd-collection-card__eyebrow">Coleção</p>
                        <div class="yd-collection-card__title" title="${escapeHtml(col.name || '')}">${titleHtml}</div>
                        <p class="yd-collection-card__meta">${n ? videoCountLabel(n) : 'Vazia'}</p>
                        ${folderCategorySummaryHtml(col.id, 2)}
                    </button>
                `);
                setCollectionCover(card.find('.yd-collection-cover'), cover, col.name);
                card.on('click', () => openCollectionById(col.id, { mount: 'videos' }));
                $grid.append(card);
            });
        } else {
            $collectionsSection.addClass('d-none');
        }

        if (hasAvulsos) {
            $avulsosSection.removeClass('d-none');
            $avulsosHeading.toggleClass('d-none', !hasCollections);
            sortMediaList(shownAvulsos, listSortMode('videoSort'))
                .forEach((video) => appendVideoRow(container, video, term));
        } else {
            $avulsosHeading.addClass('d-none');
            $avulsosSection.addClass('d-none');
        }
    }

    function appendVideoRow(container, video, searchTerm) {
        const isActive = video.id === currentVideoId;
        const statusBadge = getStatusBadge(video.download_status, video.id);

        const item = $(`
            <a href="#" class="yd-media-item ${isActive ? 'active' : ''}"
               data-id="${escapeHtml(video.id)}">
                <div class="d-flex w-100 align-items-center">
                    <div class="me-3">
                        <div class="yd-media-thumb yd-media-thumb--video">
                            <i class="bi bi-camera-video"></i>
                        </div>
                    </div>
                    <div class="flex-grow-1 min-width-0">
                        <h6 class="yd-media-title text-truncate">${highlightText(video.title || video.name, searchTerm)}</h6>
                        <div class="yd-media-meta">
                            <span class="me-3"><i class="bi bi-hdd me-1"></i>${formatFileSize(video.filesize)}</span>
                            <span class="me-3"><i class="bi bi-aspect-ratio me-1"></i>${escapeHtml(video.resolution || '-')}</span>
                            <span class="me-3"><i class="bi bi-clock me-1"></i>${formatDuration(video.duration)}</span>
                            ${playCountBadge('video', video)}
                            ${watchProgressHtml(video)}
                        </div>
                        ${mediaCategoryChipsHtml('video', video.id)}
                        <div class="yd-media-path text-truncate font-monospace mt-1" title="${escapeHtml(video.path || '')}">
                            <i class="bi bi-folder2-open me-1"></i><span class="yd-media-path__text">${escapeHtml(video.path || '(sem caminho registrado)')}</span>
                            ${video.path ? `<button type="button" class="btn btn-link p-0 ms-1 align-baseline copy-path-btn" data-path="${escapeHtml(video.path)}" title="Copiar caminho"><i class="bi bi-clipboard"></i></button>` : ''}
                        </div>
                    </div>
                    <div class="ms-2 yd-action-group">
                        ${statusBadge}
                        <button class="btn btn-sm btn-danger yd-action-btn play-video-btn" data-id="${escapeHtml(video.id)}"
                                ${video.download_status !== 'ready' ? 'disabled' : ''} title="Reproduzir">
                            <i class="bi bi-play-fill"></i>
                        </button>
                        ${mediaLibraryButtonsHtml()}
                        <button class="btn btn-sm btn-outline-danger yd-action-btn delete-video-btn" data-id="${escapeHtml(video.id)}" title="Excluir">
                            <i class="bi bi-trash"></i>
                        </button>
                    </div>
                </div>
            </a>
        `);

        item.find('.play-video-btn').on('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            if (video.download_status === 'ready') {
                playVideo(video);
            }
        });

        item.find('.delete-video-btn').on('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            confirmDeleteVideo(video);
        });
        bindMediaLibraryButtons(item, 'video', video);

        item.find('.copy-path-btn').on('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            copyPathToClipboard(video.path);
        });

        item.on('click', (e) => {
            e.preventDefault();
            if (video.download_status === 'ready') {
                playVideo(video);
            }
        });

        container.append(item);
    }

    function videoStreamUrl(video) {
        const id = encodeURIComponent(video.youtube_id || video.id);
        return `${API_BASE_URL}/video/stream/${id}?token=${encodeURIComponent(authToken)}`;
    }

    function hideVideoLoading() {
        $('#videoLoadingOverlay').removeClass('d-flex').addClass('d-none');
    }

    /**
     * Toca direto do servidor (HTTP Range): começa em segundos e permite
     * pular para qualquer ponto sem baixar o arquivo inteiro.
     */
    function playVideo(video) {
        if (!video) return;
        if (!authToken) {
            showToast('Não autenticado', 'error');
            return;
        }

        const videoPlayer = document.getElementById('videoPlayer');
        if (currentVideo && currentVideo.id !== video.id) {
            saveCurrentVideoProgress(videoPlayer);
        }
        cancelNextEpisode();
        currentVideoId = video.id;
        currentVideo = video;
        $('#currentVideoTitle').text(video.title || video.name);

        $('#videoList .yd-media-item').removeClass('active');
        $(`#videoList .yd-media-item[data-id="${CSS.escape(String(video.id))}"]`).addClass('active');
        $('.yd-collection-episode').removeClass('is-playing');
        $(`.yd-collection-episode[data-id="${CSS.escape(String(video.id))}"]`).addClass('is-playing');

        $('#videoLoadingOverlay').removeClass('d-none').addClass('d-flex');

        pendingVideoSeek = videoResumePosition(video, NaN);
        announceVideoResume = pendingVideoSeek > 0;
        lastProgressSavedAt = 0;
        videoPlayer.src = videoStreamUrl(video);
        videoPlayTracker.start(video.id);
        syncEpisodeNav();

        const playPromise = videoPlayer.play();
        if (playPromise && typeof playPromise.catch === 'function') {
            playPromise.catch((err) => {
                // AbortError = outro vídeo foi escolhido antes de começar.
                if (err && err.name !== 'AbortError') console.warn('Video play error:', err);
            });
        }
    }

    /**
     * O token na URL do stream vale 30 min. Depois disso, um novo pedido
     * Range (pular, retomar após pausa longa) recebe 403 e o elemento dá
     * 'error'. Renova o token, recarrega o src e volta ao mesmo ponto.
     * Uma tentativa por item a cada minuto; se falhar de novo, desiste.
     */
    const STREAM_RECOVERY_WINDOW_MS = 60 * 1000;

    function installStreamRecovery(media, { currentKey, restore, giveUp }) {
        let last = { key: null, at: 0 };
        media.addEventListener('error', async () => {
            const err = media.error;
            if (!err || err.code === 1 /* MEDIA_ERR_ABORTED */) return;
            const key = currentKey();
            if (!key) return;
            const now = Date.now();
            if (last.key === key && now - last.at < STREAM_RECOVERY_WINDOW_MS) {
                giveUp();
                return;
            }
            last = { key, at: now };
            const resumeAt = media.currentTime || 0;
            try {
                await requestToken();
            } catch (e) {
                giveUp();
                return;
            }
            if (currentKey() !== key) return;  // trocou de item enquanto isso
            restore(resumeAt);
        });
    }

    function switchToVideosTab() {
        const tab = document.getElementById('video-tab');
        if (tab) {
            bootstrap.Tab.getOrCreateInstance(tab).show();
        }
    }

    function showVideosLibraryView() {
        collectionOpenOnVideos = false;
        $('#videosCollectionView').addClass('d-none');
        $('#videosLibraryView').removeClass('d-none');
    }

    function showVideosCollectionView() {
        collectionOpenOnVideos = true;
        $('#videosLibraryView').addClass('d-none');
        $('#videosCollectionView').removeClass('d-none');
    }

    function showVideosCollectionLoading() {
        showVideosCollectionView();
        $('#videosCollectionChrome').html(`
            <div class="yd-empty-state">
                <div class="spinner-border text-danger mb-3" role="status">
                    <span class="visually-hidden">Carregando...</span>
                </div>
                <p class="mb-0">Carregando coleção...</p>
            </div>
        `);
    }

    function firstReadyCollectionVideo(videos) {
        return (videos || []).find((v) => v.download_status === 'ready') || null;
    }

    function playFirstReadyCollectionEpisode() {
        const ready = firstReadyCollectionVideo(
            currentCollection && currentCollection.videos
        );
        if (ready) {
            playVideo(ready);
        }
    }

    function playCollectionEpisode(video, fromFolders) {
        if (!video || video.download_status !== 'ready') {
            return;
        }
        const folderId = currentCollection && currentCollection.folder
            ? currentCollection.folder.id
            : null;
        if (fromFolders && folderId) {
            pendingCollectionPlay = { folderId, videoId: video.id };
            showVideosCollectionLoading();
            switchToVideosTab();
            return;
        }
        playVideo(video);
    }

    async function openCollectionById(folderId, opts = {}) {
        const { autoplay = false, playVideoId = null, mount = 'videos' } = opts;
        if (!authToken) {
            await authenticate();
            return;
        }
        if (mount === 'videos') {
            showVideosCollectionLoading();
        }
        try {
            const folder = await $.ajax({
                url: `${API_BASE_URL}/folders/${folderId}`,
                method: 'GET',
                headers: getAuthHeaders(),
            });
            if ((folder.kind || '') !== 'playlist') {
                if (mount === 'videos') {
                    showToast('Erro ao abrir coleção', 'error');
                    showVideosLibraryView();
                }
                return;
            }
            currentCollection = {
                folder,
                videos: folder.videos || [],
            };
            if (mount === 'videos') {
                renderCollectionChrome(
                    $('#videosCollectionChrome'),
                    currentCollection,
                    { context: 'videos' }
                );
                showVideosCollectionView();
            }
            if (playVideoId) {
                const episode = currentCollection.videos.find((v) => v.id === playVideoId);
                if (episode) playVideo(episode);
            } else if (autoplay) {
                playFirstReadyCollectionEpisode();
            }
        } catch (error) {
            console.error('Error opening collection:', error);
            if (error.status === 401) {
                authenticate();
                return;
            }
            if (mount === 'videos') {
                showToast('Erro ao abrir coleção', 'error');
                showVideosLibraryView();
            }
        }
    }

    async function refreshOpenCollectionEpisodes() {
        if (!currentCollection || !currentCollection.folder) return;
        try {
            const folder = await $.ajax({
                url: `${API_BASE_URL}/folders/${currentCollection.folder.id}`,
                method: 'GET',
                headers: getAuthHeaders(),
            });
            currentCollection = {
                folder,
                videos: folder.videos || [],
            };
            if (collectionOpenOnVideos) {
                renderCollectionChrome(
                    $('#videosCollectionChrome'),
                    currentCollection,
                    { context: 'videos' }
                );
            }
            const pathFolder = folderPath[folderPath.length - 1];
            if (pathFolder && pathFolder.kind === 'playlist' && pathFolder.id === folder.id) {
                renderCollectionChrome(
                    $('#folderItemList'),
                    currentCollection,
                    { context: 'folders' }
                );
                $('#folderItemCount').text(videoCountLabel(currentCollection.videos.length));
            }
        } catch (error) {
            console.error('Error refreshing collection:', error);
        }
    }

    function renderCollectionChrome($container, collection, opts = {}) {
        syncEpisodeNav();
        const { context = 'videos', error = false, onRetry = null } = opts;
        const fromFolders = context === 'folders';
        $container.empty();

        if (error) {
            $container.html(`
                <div class="alert alert-danger d-flex align-items-center justify-content-between mb-0" role="alert">
                    <span>Não foi possível abrir a coleção.</span>
                    <button type="button" class="btn btn-sm btn-outline-danger js-collection-retry">Tentar novamente</button>
                </div>
            `);
            $container.find('.js-collection-retry').on('click', () => {
                if (typeof onRetry === 'function') onRetry();
            });
            return;
        }

        const folder = collection.folder || {};
        const videos = collection.videos || [];
        const title = folder.name || 'Coleção';
        const cover = collectionCoverUrl(folder, videos);
        const readyCount = videos.filter((v) => v.download_status === 'ready').length;
        const n = videos.length;
        let meta = videoCountLabel(n);
        if (n > 0 && readyCount < n) {
            meta += ` · ${readyCount} pronto${readyCount === 1 ? '' : 's'}`;
        }
        const hasReady = readyCount > 0;
        const playDisabledAttrs = hasReady
            ? ''
            : 'disabled aria-disabled="true" title="Nenhum vídeo pronto ainda" aria-label="Nenhum vídeo pronto ainda"';

        const hero = $(`
            <div class="yd-collection-hero card mb-3 overflow-hidden">
                <div class="yd-collection-hero__backdrop" aria-hidden="true"></div>
                <div class="card-body yd-collection-hero__body">
                    <div class="d-flex flex-column flex-md-row gap-4 align-items-center align-items-md-start">
                        <div class="yd-collection-cover yd-collection-cover--lg"></div>
                        <div class="flex-grow-1 text-center text-md-start min-width-0 w-100">
                            <p class="text-uppercase small text-secondary mb-1">Coleção</p>
                            <h3 class="yd-collection-title text-truncate mb-1" title="${escapeHtml(title)}">${escapeHtml(title)}</h3>
                            <p class="text-secondary small mb-2">${escapeHtml(meta)}</p>
                            ${folder.description ? `<p class="small mb-2 yd-collection-desc">${escapeHtml(folder.description)}</p>` : ''}
                            ${folderCategorySummaryHtml(folder.id, 10, 'justify-content-center justify-content-md-start mb-3')}
                            <div class="d-flex flex-wrap gap-2 justify-content-center justify-content-md-start">
                                <button type="button" class="btn btn-danger js-collection-play" ${playDisabledAttrs}>
                                    <i class="bi bi-play-fill me-1"></i>Reproduzir
                                </button>
                                ${fromFolders ? '' : `
                                <button type="button" class="btn btn-outline-secondary js-collection-edit">
                                    <i class="bi bi-pencil me-1"></i>Editar
                                </button>
                                <button type="button" class="btn btn-outline-danger js-collection-delete" title="Excluir a coleção (os vídeos continuam na biblioteca)">
                                    <i class="bi bi-trash me-1"></i>Excluir
                                </button>`}
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        `);
        setCollectionCover(hero.find('.yd-collection-cover'), cover, title);
        if (cover) {
            hero.find('.yd-collection-hero__backdrop').css('background-image', `url("${cover}")`);
        }
        hero.find('.js-collection-play').on('click', () => {
            playCollectionEpisode(firstReadyCollectionVideo(videos), fromFolders);
        });
        hero.find('.js-collection-edit').on('click', () => openCollectionModal(folder));
        armConfirmButton(hero.find('.js-collection-delete'), () => deleteCollection(folder));
        $container.append(hero);

        const listCard = $('<div class="card"></div>');
        const list = $('<div class="list-group list-group-flush yd-scroll-container"></div>');
        if (!videos.length) {
            list.html(`
                <div class="yd-empty-state">
                    <i class="bi bi-collection-play yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Nenhum vídeo nesta coleção</p>
                    <p class="yd-empty-state__desc">Use o botão <i class="bi bi-collection-play"></i> em qualquer vídeo para adicioná-lo aqui.</p>
                </div>
            `);
        } else {
            videos.forEach((video) => {
                const ready = video.download_status === 'ready';
                const playing = video.id === currentVideoId;
                const num = video.track_number != null ? video.track_number : '·';
                const episodeTitle = video.title || video.name || '';
                const statusBadge = getStatusBadge(video.download_status, video.id);
                const row = $(`
                    <div class="yd-collection-episode ${ready ? 'is-ready' : ''} ${playing ? 'is-playing' : ''}"
                         data-id="${escapeHtml(video.id)}">
                        <span class="yd-collection-episode__num">${escapeHtml(String(num))}</span>
                        <div class="yd-collection-episode__meta">
                            <span class="yd-collection-episode__title" title="${escapeHtml(episodeTitle)}">${escapeHtml(episodeTitle)}</span>
                            ${mediaCategoryChipsHtml('video', video.id)}
                        </div>
                        ${watchProgressHtml(video)}
                        ${playCountBadge('video', video, 'yd-collection-episode__plays')}
                        <span class="yd-collection-episode__duration">${formatDuration(video.duration)}</span>
                        ${statusBadge}
                        <button type="button"
                                class="btn btn-sm btn-outline-danger yd-action-btn js-collection-episode-play"
                                aria-label="Reproduzir ${escapeHtml(episodeTitle)}"
                                ${ready ? '' : 'disabled'}>
                            <i class="bi bi-play-fill"></i>
                        </button>
                        <span class="yd-collection-episode__lib">${mediaLibraryButtonsHtml()}</span>
                    </div>
                `);
                bindMediaLibraryButtons(row, 'video', video);
                row.find('.js-collection-episode-play').on('click', (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    playCollectionEpisode(video, fromFolders);
                });
                row.on('click', () => {
                    if (ready) playCollectionEpisode(video, fromFolders);
                });
                list.append(row);
            });
        }
        listCard.append(list);
        $container.append(listCard);
    }

    // ========================================
    // Download Functions
    // ========================================
    // URL é playlist quando contém `list=` E NÃO contém `v=`.
    // URLs com ambos (watch?v=...&list=...) são vídeo único.
    function isPlaylistUrl(url) {
        try {
            const params = new URL(url).searchParams;
            return params.has('list') && !params.has('v');
        } catch (_) {
            return false;
        }
    }

    function populateAddToAlbumSelect() {
        const $select = $('#addToAlbumSelect');
        if (!$select.length) return;
        const previous = $select.val();
        $select.empty();
        $select.append($('<option>', { value: '', text: 'Selecione um álbum' }));
        (currentAlbums || []).forEach((album) => {
            if (!album || !album.id) return;
            $select.append($('<option>', {
                value: album.id,
                text: album.name || 'Álbum'
            }));
        });
        if (previous) {
            $select.val(previous);
            if ($select.val() !== previous) {
                $select.val('');
            }
        }
    }

    function setAddToAlbumSelectVisible(visible) {
        const $wrap = $('#addToAlbumSelectWrap');
        const $select = $('#addToAlbumSelect');
        if (visible) {
            $wrap.removeClass('d-none');
            $select.prop('disabled', false);
        } else {
            $wrap.addClass('d-none');
            $select.prop('disabled', true);
        }
    }

    function syncAddToAlbumBlock() {
        const url = ($('#audioUrl').val() || '').trim();
        const hideForPlaylist = Boolean(url) && isPlaylistUrl(url);
        $('#addToAlbumBlock').toggleClass('d-none', hideForPlaylist);
    }

    async function downloadAudio() {
        const url = $('#audioUrl').val().trim();
        const highQuality = $('#highQuality').is(':checked');
        const addToAlbum = $('#addToAlbum').is(':checked');
        const folderId = ($('#addToAlbumSelect').val() || '').trim();

        if (!validateYouTubeUrl(url)) {
            showToast('Por favor, insira uma URL válida do YouTube ou Instagram', 'warning');
            return;
        }

        if (!authToken) {
            showToast('Não autenticado', 'error');
            return;
        }

        if (isPlaylistUrl(url)) {
            await downloadAudioPlaylist(url, highQuality);
            return;
        }

        if (addToAlbum && !folderId) {
            showToast('Selecione um álbum', 'error');
            return;
        }

        try {
            showLoading('Iniciando download de áudio...');

            const payload = {
                url: url,
                high_quality: highQuality
            };
            if (addToAlbum && folderId) {
                payload.folder_id = folderId;
            }

            const response = await $.ajax({
                url: `${API_BASE_URL}/audio/download`,
                method: 'POST',
                headers: getAuthHeaders(),
                data: JSON.stringify(payload)
            });

            hideLoading();

            if (response.status === 'processando') {
                showToast(
                    addToAlbum ? 'Faixa adicionada ao álbum' : 'Download de áudio iniciado com sucesso!',
                    'success'
                );
                $('#audioUrl').val('');
                syncAddToAlbumBlock();

                // Add to active downloads
                addActiveDownload(response.audio_id, 'audio', response.title || 'Áudio');

                // Start polling for status
                pollDownloadStatus(response.audio_id, 'audio');
            } else {
                showToast('Falha ao iniciar download', 'error');
            }

        } catch (error) {
            hideLoading();
            console.error('Error downloading audio:', error);
            const message = error.responseJSON?.detail || 'Erro ao fazer download';
            showToast(message, 'error');
        }
    }

    async function downloadAudioPlaylist(url, highQuality) {
        try {
            showLoading('Enfileirando playlist de áudio...');

            // PlaylistDownloadRequest (app/models/audio.py): url, high_quality.
            // skip_existing tem default no backend (True) e não há controle na UI — omitido.
            const response = await $.ajax({
                url: `${API_BASE_URL}/audio/playlist`,
                method: 'POST',
                headers: getAuthHeaders(),
                data: JSON.stringify({
                    url: url,
                    high_quality: highQuality
                })
            });

            hideLoading();

            // PlaylistDownloadResponse: playlist_title, total_items, queued_items, skipped_items, tasks[]
            const tasks = response.tasks || [];
            const queued = response.queued_items || 0;
            const folderId = response.folder_id;
            const polls = [];

            tasks.forEach((task) => {
                // Pular itens já existentes ou sem registro no DB.
                if (task.skipped || !task.item_id) {
                    return;
                }
                addActiveDownload(task.item_id, 'audio', task.title || 'Áudio');
                polls.push(pollDownloadStatus(task.item_id, 'audio'));
            });

            showToast(`Playlist enfileirada para download (${queued} itens)`, 'success');
            $('#audioUrl').val('');
            syncAddToAlbumBlock();
            loadAlbums();

            // window.confirm bloqueia a thread antes do repaint: sem esta pausa, o
            // modal de loading (fade do Bootstrap + limpezas de hideLoading em até
            // 300ms) fica congelado na tela atrás do diálogo.
            if (folderId) {
                await new Promise((resolve) => setTimeout(resolve, 350));
            }

            if (folderId && window.confirm('Abrir o álbum na aba Álbuns?')) {
                openAlbumById(folderId, { autoplay: false });
            }

            if (folderId) {
                Promise.all(polls)
                    .then((results) => finishPlaylistCleanup(folderId, results))
                    .catch((err) => {
                        console.error('Error waiting playlist downloads:', err);
                        finishPlaylistCleanup(folderId, []);
                    });
            }

        } catch (error) {
            hideLoading();
            console.error('Error downloading audio playlist:', error);
            const message = error.responseJSON?.detail || 'Erro ao enfileirar playlist';
            showToast(message, 'error');
        }
    }

    async function downloadVideo() {
        const url = $('#videoUrl').val().trim();
        const resolution = $('#videoResolution').val();

        if (!validateYouTubeUrl(url)) {
            showToast('Por favor, insira uma URL válida do YouTube ou Instagram', 'warning');
            return;
        }

        if (!authToken) {
            showToast('Não autenticado', 'error');
            return;
        }

        if (isPlaylistUrl(url)) {
            await downloadVideoPlaylist(url, resolution);
            return;
        }

        try {
            showLoading('Iniciando download de vídeo...');

            const response = await $.ajax({
                url: `${API_BASE_URL}/video/download`,
                method: 'POST',
                headers: getAuthHeaders(),
                data: JSON.stringify({
                    url: url,
                    resolution: resolution
                })
            });

            hideLoading();

            if (response.status === 'processando') {
                showToast(`Download de vídeo iniciado (${resolution})!`, 'success');
                $('#videoUrl').val('');

                // Add to active downloads
                addActiveDownload(response.video_id, 'video', 'Vídeo');

                // Start polling for status
                pollDownloadStatus(response.video_id, 'video');
            } else {
                showToast('Falha ao iniciar download', 'error');
            }

        } catch (error) {
            hideLoading();
            console.error('Error downloading video:', error);
            const message = error.responseJSON?.detail || 'Erro ao fazer download';
            showToast(message, 'error');
        }
    }

    async function downloadVideoPlaylist(url, resolution) {
        try {
            showLoading('Enfileirando playlist de vídeo...');

            // PlaylistDownloadRequest (app/models/audio.py): url, resolution.
            // skip_existing tem default no backend (True) e não há controle na UI — omitido.
            const response = await $.ajax({
                url: `${API_BASE_URL}/video/playlist`,
                method: 'POST',
                headers: getAuthHeaders(),
                data: JSON.stringify({
                    url: url,
                    resolution: resolution
                })
            });

            hideLoading();

            const tasks = response.tasks || [];
            const queued = response.queued_items || 0;

            tasks.forEach((task) => {
                if (task.skipped || !task.item_id) {
                    return;
                }
                addActiveDownload(task.item_id, 'video', task.title || 'Vídeo');
                pollDownloadStatus(task.item_id, 'video');
            });

            showToast(`Playlist de vídeo enfileirada para download (${queued} itens)`, 'success');
            $('#videoUrl').val('');
            loadVideoList();
            loadFolders(currentFolderId);

        } catch (error) {
            hideLoading();
            console.error('Error downloading video playlist:', error);
            const message = error.responseJSON?.detail || 'Erro ao enfileirar playlist';
            showToast(message, 'error');
        }
    }

    function addActiveDownload(id, type, title) {
        // Não adicionar se já existe
        if (activeDownloads.has(id)) {
            return;
        }
        activeDownloads.set(id, { type, title, progress: 0, status: 'downloading' });
        updateProgressUI();
    }

    function buildRingProgress(progress, status) {
        const p = Math.min(100, Math.max(0, progress));
        let fillClass = '';
        if (status === 'error')   fillClass = 'yd-ring__fill--error';
        else if (p >= 100)        fillClass = 'yd-ring__fill--success';
        else if (p >= 95)         fillClass = 'yd-ring__fill--converting';
        const label = p >= 100 ? '✓' : `${p}%`;
        // r=15.9 → circunferência ≈ 100, então stroke-dasharray usa o próprio percentual
        return `<div class="yd-ring-progress" title="${p}%">
                    <svg class="yd-ring" viewBox="0 0 36 36">
                        <circle class="yd-ring__track" cx="18" cy="18" r="15.9" stroke-width="2.5"/>
                        <circle class="yd-ring__fill ${fillClass}" cx="18" cy="18" r="15.9"
                                stroke-width="2.5"
                                stroke-dasharray="${p} 100"
                                transform="rotate(-90 18 18)"/>
                    </svg>
                    <span class="yd-ring__text">${label}</span>
                </div>`;
    }

    function updateProgressUI() {
        const container = $('#progressContainer');
        const card = $('#progressCard');

        if (activeDownloads.size === 0) {
            card.hide();
            return;
        }

        card.show();
        container.empty();

        activeDownloads.forEach((download, id) => {
            const icon = download.type === 'video' ? 'bi-camera-video' : 'bi-music-note';

            let statusLabel = 'Baixando...';
            let statusIcon = 'bi-arrow-down-circle';
            let fillClass = 'yd-progress-bar__fill--active';
            if (download.progress >= 95 && download.progress < 100) {
                statusLabel = 'Convertendo...';
                statusIcon = 'bi-gear';
            } else if (download.progress >= 100) {
                statusLabel = 'Concluído';
                statusIcon = 'bi-check-circle';
                fillClass = 'yd-progress-bar__fill--success';
            }

            if (download.status === 'error') {
                statusLabel = 'Erro';
                statusIcon = 'bi-x-circle';
                fillClass = 'yd-progress-bar__fill--error';
            }

            const progressItem = $(`
                <div class="yd-download-item" data-download-id="${escapeHtml(id)}">
                    <div class="d-flex justify-content-between align-items-center mb-2">
                        <span class="d-flex align-items-center gap-2">
                            <i class="bi ${icon}" style="color: var(--yd-accent-primary)"></i>
                            <span class="text-truncate yd-media-title" style="max-width: 300px;">${escapeHtml(download.title)}</span>
                        </span>
                        <span class="d-flex align-items-center gap-2">
                            <span class="yd-badge yd-badge--pending"><i class="bi ${statusIcon} me-1"></i>${statusLabel}</span>
                            ${buildRingProgress(download.progress, download.status)}
                        </span>
                    </div>
                    <div class="yd-progress-bar">
                        <div class="yd-progress-bar__fill ${fillClass}"
                             style="width: ${download.progress}%"></div>
                    </div>
                </div>
            `);

            container.append(progressItem);
        });

        // Atualiza o anel nos itens da lista de áudio/vídeo in-place
        activeDownloads.forEach((download, id) => {
            const badge = $(`[data-badge-id="${CSS.escape(String(id))}"]`);
            if (badge.length) {
                badge.html(buildRingProgress(download.progress, download.status));
            }
        });
    }

    /** Resolves on ready, error, or poll catch. Single-audio callers need not await. */
    async function pollDownloadStatus(id, type) {
        if (!authToken) return { status: 'stopped', id };

        const endpoint = type === 'video' ?
            `${API_BASE_URL}/video/download-status/${id}` :
            `${API_BASE_URL}/audio/download-status/${id}`;

        while (authToken) {
            try {
                const response = await $.ajax({
                    url: endpoint,
                    method: 'GET',
                    headers: getAuthHeaders()
                });

                const download = activeDownloads.get(id);
                if (!download) {
                    return { status: 'stopped', id };
                }

                download.progress = Number(response.download_progress) || 0;
                download.status = response.download_status;
                updateProgressUI();

                if (response.download_status === 'ready') {
                    showToast(`Download concluído: ${download.title}`, 'success');
                    activeDownloads.delete(id);
                    updateProgressUI();

                    if (type === 'video') {
                        loadVideoList();
                        const pathFolder = folderPath[folderPath.length - 1];
                        if (pathFolder && pathFolder.kind === 'playlist') {
                            loadFolderItems(pathFolder.id);
                        }
                    } else loadAudioList();
                    return { status: 'ready', id };
                }

                if (response.download_status === 'error') {
                    showToast(`Erro no download: ${download.title}`, 'error');
                    activeDownloads.delete(id);
                    updateProgressUI();
                    return { status: 'error', id };
                }

                await new Promise(resolve => setTimeout(resolve, 2000));
            } catch (error) {
                console.error('Error polling status:', error);
                return { status: 'error', id };
            }
        }

        return { status: 'stopped', id };
    }

    async function finishPlaylistCleanup(folderId, stats) {
        if (!folderId || !authToken) return;

        const maxAttempts = 150;
        let album = null;
        let removed = 0;

        for (let attempt = 0; attempt < maxAttempts; attempt++) {
            try {
                album = await $.ajax({
                    url: `${API_BASE_URL}/albums/${folderId}`,
                    method: 'GET',
                    headers: getAuthHeaders()
                });
                const stillDownloading = (album.tracks || []).some(
                    t => t && t.download_status === 'downloading'
                );
                if (!stillDownloading) break;
            } catch (err) {
                console.error('Error fetching album during playlist cleanup:', err);
                if (err && err.status === 404) break;
            }
            if (attempt < maxAttempts - 1) {
                await new Promise(resolve => setTimeout(resolve, 2000));
            }
        }

        const errorTracks = ((album && album.tracks) || []).filter(
            t => t && t.download_status === 'error' && t.id
        );

        for (const track of errorTracks) {
            try {
                await $.ajax({
                    url: `${API_BASE_URL}/audio/${track.id}`,
                    method: 'DELETE',
                    headers: getAuthHeaders(),
                    timeout: 30000
                });
                removed += 1;
            } catch (err) {
                if (err && err.status === 404) {
                    removed += 1;
                } else {
                    console.error('Error deleting playlist error track:', err);
                }
            }
        }

        if (currentAlbum && currentAlbum.id === folderId) {
            await reloadCurrentAlbum();
        }

        if (removed > 0) {
            const removal = removed === 1
                ? '1 faixa indisponível removida'
                : `${removed} faixas indisponíveis removidas`;
            showToast(`Download da playlist concluído. ${removal}.`, 'warning');
        } else {
            showToast('Download da playlist concluído', 'success');
        }
    }

    // ========================================
    // Delete Functions
    // ========================================
    const deleteModalEl = document.getElementById('deleteModal');
    const deleteModal = new bootstrap.Modal(deleteModalEl);
    let pendingDeleteItem = null;
    let pendingDeleteType = null;

    function confirmDeleteAudio(audio) {
        const title = audio.title || audio.name || audio.id;
        pendingDeleteItem = audio;
        pendingDeleteType = 'audio';
        $('#deleteItemTitle').text(`"${title}"`);
        $('#deleteModalLabel').html('<i class="bi bi-exclamation-triangle-fill text-warning me-2"></i>Excluir Áudio');
        deleteModal.show();
    }

    function confirmDeleteVideo(video) {
        const title = video.title || video.name || video.id;
        pendingDeleteItem = video;
        pendingDeleteType = 'video';
        $('#deleteItemTitle').text(`"${title}"`);
        $('#deleteModalLabel').html('<i class="bi bi-exclamation-triangle-fill text-warning me-2"></i>Excluir Vídeo');
        deleteModal.show();
    }

    // Handle confirm delete button click
    $('#confirmDeleteBtn').on('click', function() {
        deleteModal.hide();
        if (pendingDeleteTranscriptionId) {
            deleteTranscription(pendingDeleteTranscriptionId, pendingDeleteTranscriptionOptions);
            pendingDeleteTranscriptionId = null;
            pendingDeleteTranscriptionTitle = null;
        } else if (pendingDeleteFolder && pendingDeleteType === 'folder') {
            deleteFolder(pendingDeleteFolder.id);
            pendingDeleteFolder = null;
            pendingDeleteType = null;
        } else if (pendingDeleteType === 'album-errors') {
            const ids = (pendingDeleteItem && pendingDeleteItem.ids) || [];
            pendingDeleteItem = null;
            pendingDeleteType = null;
            deleteAlbumErrorTracks(ids);
        } else if (pendingDeleteItem && pendingDeleteType) {
            if (pendingDeleteType === 'audio') {
                deleteAudio(pendingDeleteItem.id);
            } else if (pendingDeleteType === 'video') {
                deleteVideo(pendingDeleteItem.id);
            }
            pendingDeleteItem = null;
            pendingDeleteType = null;
        }
    });

    // Clear pending delete on modal close
    deleteModalEl.addEventListener('hidden.bs.modal', function() {
        pendingDeleteItem = null;
        pendingDeleteType = null;
        pendingDeleteTranscriptionId = null;
        pendingDeleteTranscriptionTitle = null;
        pendingDeleteFolder = null;
    });

    async function deleteAudio(audioId) {
        if (!authToken) {
            showToast('Não autenticado', 'error');
            return;
        }

        try {
            showLoading('Excluindo áudio...');

            await $.ajax({
                url: `${API_BASE_URL}/audio/${audioId}`,
                method: 'DELETE',
                headers: getAuthHeaders(),
                timeout: 30000 // 30 segundos
            });

            // Tira o áudio excluído da fila; se era a faixa atual, para o player.
            removeTrackFromPlayer(audioId);

            // Atualiza a lista e depois fecha o loading
            await loadAudioList();
            if (currentAlbum && currentAlbum.id) {
                await reloadCurrentAlbum();
            }
            hideLoading();
            showToast('Áudio excluído com sucesso!', 'success');
            loadCategoryData();  // contagens e resumos por pasta mudam

        } catch (error) {
            hideLoading();
            console.error('Error deleting audio:', error);
            showToast(formatDeleteError(error, 'áudio'), 'error');
        }
    }

    function formatDeleteError(error, entity) {
        if (error?.responseJSON?.detail) return error.responseJSON.detail;
        if (error?.status === 0 || error?.readyState === 0) {
            return `Servidor não respondeu. Verifique se o backend está rodando em ${API_BASE_URL}.`;
        }
        if (error?.statusText === 'timeout') {
            return `Tempo esgotado ao excluir ${entity}. Tente novamente.`;
        }
        if (error?.status >= 500) {
            return `Erro interno ao excluir ${entity} (HTTP ${error.status}). Veja os logs do servidor.`;
        }
        return `Erro ao excluir ${entity}`;
    }

    async function deleteVideo(videoId) {
        if (!authToken) {
            showToast('Não autenticado', 'error');
            return;
        }

        try {
            showLoading('Excluindo vídeo...');

            await $.ajax({
                url: `${API_BASE_URL}/video/${videoId}`,
                method: 'DELETE',
                headers: getAuthHeaders(),
                timeout: 30000 // 30 segundos
            });

            // Se o vídeo excluído estava tocando, parar o player
            if (currentVideoId === videoId) {
                const videoPlayer = document.getElementById('videoPlayer');
                // Limpar o estado antes: sem item atual, a recuperação de
                // stream não tenta recarregar o vídeo excluído.
                currentVideo = null;
                currentVideoId = null;
                cancelNextEpisode();
                videoPlayer.pause();
                videoPlayer.removeAttribute('src');
                videoPlayer.load();
                syncEpisodeNav();
                $('#currentVideoTitle').text('Selecione um vídeo para reproduzir');
            }

            // Atualiza a lista e depois fecha o loading
            await loadVideoList();
            hideLoading();
            showToast('Vídeo excluído com sucesso!', 'success');
            loadCategoryData();  // contagens e resumos por pasta mudam

        } catch (error) {
            hideLoading();
            console.error('Error deleting video:', error);
            showToast(formatDeleteError(error, 'vídeo'), 'error');
        }
    }

    // ========================================
    // Transcription Functions
    // ========================================
    // Fluxo da aba: currentTranscriptionMedia é a fonte de verdade (o poller a
    // atualiza). refreshTranscriptionView() aplica busca ∩ tipo ∩ categoria,
    // calcula os contadores, aplica o filtro "Transcrito" e sincroniza o DOM,
    // que contém só as primeiras `transcriptionRenderedCount` linhas.
    const TRANSCRIPTION_BLOCK_SIZE = 50;
    const TRANSCRIPTION_BATCH_LIMIT = 2000;  // teto por requisição da API
    const TRANSCRIPTION_VIEWER_KEY = 'yd-transcription-viewer-open';

    let transcriptionTypeFilter = 'all';     // 'all' | 'audio' | 'video'
    let transcriptionCategoryFilter = '';    // '' | CATEGORY_FILTER_NONE | id
    let filteredTranscriptionMedia = [];     // lista filtrada inteira, na ordem
    let transcriptionRenderedCount = 0;
    let transcriptionContentResult = null;   // { term, snippets: Map(chave -> {snippet, match_count}), stale? }
    let transcriptionViewTerm = '';
    let transcriptionLoadSeq = 0;
    // Sobe a cada envio/exclusão feito aqui: descarta respostas de listagem
    // pedidas antes da mudança, que trariam o status antigo de volta.
    let transcriptionMutationSeq = 0;
    const transcriptionByKey = new Map();    // id|tipo -> mídia
    const transcriptionRowByKey = new Map(); // id|tipo -> linha já desenhada
    const selectedTranscriptions = new Set();
    const submittingTranscriptions = new Set();
    const retranscribingKeys = new Set();
    let transcriptionBatch = null;           // { pending:Set, ended, failed }
    let transcriptionDownloadBusy = false;
    let transcriptionBatchBusy = false;
    let transcriptionCancelBusy = false;     // descarta listas pedidas durante o cancelamento
    const cancelledRetranscriptions = new Set();
    let transcriptionNotice = '';            // vai no próximo toast da lista recarregada

    function transcriptionKey(media) {
        return `${media.id}|${media.mediaType}`;
    }

    function isTranscriptionActive(media) {
        return ACTIVE_TRANSCRIPTION_STATUSES.includes(media.transcription_status);
    }

    // Elegível para o lote: não transcrito (inclui falhas) e fora da fila.
    function canTranscribe(media) {
        return media.transcription_status !== 'ended'
            && !isTranscriptionActive(media)
            && !submittingTranscriptions.has(transcriptionKey(media));
    }

    function isTranscriptionPaneActive() {
        return $('#transcription-pane').hasClass('active');
    }

    async function loadTranscriptionMediaList() {
        if (!authToken) {
            await authenticate();
            return;
        }

        const seq = ++transcriptionLoadSeq;
        const mutation = transcriptionMutationSeq;
        try {
            // Load both audios and videos
            const [audioResponse, videoResponse] = await Promise.all([
                $.ajax({
                    url: `${API_BASE_URL}/audio/list`,
                    method: 'GET',
                    headers: getAuthHeaders()
                }),
                $.ajax({
                    url: `${API_BASE_URL}/video/list-downloads`,
                    method: 'GET',
                    headers: getAuthHeaders()
                })
            ]);
            if (seq !== transcriptionLoadSeq) return;  // uma recarga mais nova venceu
            if (transcriptionCancelBusy) return;  // a fila está sendo cancelada; recarrega ao terminar
            if (mutation !== transcriptionMutationSeq) {
                loadTranscriptionMediaList();
                return;
            }

            const audios = (audioResponse.audio_files || []).map(a => ({ ...a, mediaType: 'audio' }));
            const videos = (videoResponse.videos || []).filter(v => v.download_status === 'ready').map(v => ({ ...v, mediaType: 'video' }));

            const allMedia = [...audios, ...videos].sort((a, b) => {
                const dateA = new Date(a.modified_date || 0);
                const dateB = new Date(b.modified_date || 0);
                return dateB - dateA;
            });

            const finished = [];
            allMedia.forEach(media => {
                const previous = transcriptionByKey.get(transcriptionKey(media));
                if (previous && isTranscriptionActive(previous) && !isTranscriptionActive(media)) {
                    finished.push(media);
                }
            });

            currentTranscriptionMedia = allMedia;
            transcriptionByKey.clear();
            allMedia.forEach(media => {
                transcriptionByKey.set(transcriptionKey(media), media);
                // Na fila e já com arquivo = retranscrição (sobrevive a recarregar a página).
                if (isTranscriptionActive(media) && media.transcription_path) {
                    retranscribingKeys.add(transcriptionKey(media));
                }
            });
            [selectedTranscriptions, retranscribingKeys].forEach(keys => {
                keys.forEach(key => {
                    if (!transcriptionByKey.has(key)) keys.delete(key);
                });
            });
            if (transcriptionBatch) {
                transcriptionBatch.pending.forEach(key => {
                    if (!transcriptionByKey.has(key)) transcriptionBatch.pending.delete(key);
                });
            }

            // Os textos podem ter mudado: a busca por conteúdo é refeita, com o
            // resultado anterior na tela até a resposta chegar.
            if (transcriptionContentResult) transcriptionContentResult.stale = true;
            applyTranscriptionSearch({ keepScroll: true, rebuildRows: true });
            announceFinishedTranscriptions(finished);
            startTranscriptionStatusPoller();

        } catch (error) {
            if (seq !== transcriptionLoadSeq) return;
            console.error('Error loading transcription media list:', error);
            if (error.status === 401) {
                authenticate();
            } else {
                // Mantém a lista anterior, se houver.
                refreshTranscriptionView({ keepScroll: true });
                showToast(`${transcriptionNotice ? `${transcriptionNotice}. ` : ''}Erro ao carregar lista de mídias`, 'error');
                transcriptionNotice = '';
            }
        }
    }

    // Filtro "Transcrito": Sim = concluída; Não = todo o resto (inclui na fila,
    // em andamento e com erro).
    function matchesTranscribedFilter(media) {
        if (transcribedFilter === 'all') return true;
        return (media.transcription_status === 'ended') === (transcribedFilter === 'yes');
    }

    // Busca ∩ tipo ∩ categoria (sem o filtro "Transcrito", que usa esta base
    // para os contadores). Retorna null enquanto a busca por conteúdo não chega.
    function transcriptionFilterBase() {
        const term = lastTranscriptionSearchTerm.trim();
        let items = currentTranscriptionMedia;
        if (term && transcriptionSearchMode === 'title') {
            const lower = term.toLowerCase();
            items = items.filter(m =>
                (m.title || '').toLowerCase().includes(lower) ||
                (m.name || '').toLowerCase().includes(lower)
            );
        } else if (term.length >= 2) {
            if (!transcriptionContentResult || transcriptionContentResult.term !== term) return null;
            const snippets = transcriptionContentResult.snippets;
            const matches = (m) => snippets.get(transcriptionKey(m))?.match_count || 0;
            items = items.filter(m => snippets.has(transcriptionKey(m)))
                .sort((a, b) => matches(b) - matches(a));
        }
        return items.filter(m =>
            (transcriptionTypeFilter === 'all' || m.mediaType === transcriptionTypeFilter)
            && matchesCategoryFilter(m.mediaType, m.id, transcriptionCategoryFilter)
        );
    }

    /**
     * Único ponto que redesenha #transcriptionMediaList.
     *   keepScroll:  mantém os blocos já carregados e a posição de rolagem.
     *   rebuildRows: recria as linhas (dados ou termo destacado mudaram).
     */
    function refreshTranscriptionView({ keepScroll = false, rebuildRows = false } = {}) {
        const base = transcriptionFilterBase();
        const term = lastTranscriptionSearchTerm.trim();
        const ended = base ? base.filter(m => m.transcription_status === 'ended').length : 0;
        $('#transcribedCountAll').text(base ? `(${base.length})` : '(…)');
        $('#transcribedCountYes').text(base ? `(${ended})` : '(…)');
        $('#transcribedCountNo').text(base ? `(${base.length - ended})` : '(…)');

        filteredTranscriptionMedia = base ? base.filter(matchesTranscribedFilter) : [];

        const container = document.getElementById('transcriptionMediaList');
        if (term !== transcriptionViewTerm) rebuildRows = true;
        transcriptionViewTerm = term;

        if (!filteredTranscriptionMedia.length) {
            transcriptionRowByKey.clear();
            transcriptionRenderedCount = 0;
            transcriptionListObserver.disconnect();
            renderTranscriptionEmptyState(base, term);
            updateTranscriptionToolbar();
            return;
        }

        const anchor = keepScroll ? captureTranscriptionScroll(container) : null;
        transcriptionRenderedCount = Math.min(
            filteredTranscriptionMedia.length,
            keepScroll ? Math.max(TRANSCRIPTION_BLOCK_SIZE, transcriptionRenderedCount) : TRANSCRIPTION_BLOCK_SIZE
        );
        if (rebuildRows) transcriptionRowByKey.clear();
        syncTranscriptionRows(container);
        if (anchor) restoreTranscriptionScroll(container, anchor);
        else container.scrollTop = 0;
        updateTranscriptionToolbar();
    }

    // Deixa no DOM exatamente as primeiras `transcriptionRenderedCount` linhas
    // da lista filtrada, reaproveitando as que já existem.
    function syncTranscriptionRows(container) {
        const target = filteredTranscriptionMedia.slice(0, transcriptionRenderedCount);
        const wanted = new Set(target.map(transcriptionKey));
        transcriptionRowByKey.forEach((row, key) => {
            if (!wanted.has(key)) transcriptionRowByKey.delete(key);
        });
        const kept = new Set(transcriptionRowByKey.values());
        Array.from(container.children).forEach(child => {
            if (!kept.has(child)) $(child).remove();
        });

        let cursor = container.firstElementChild;
        target.forEach(media => {
            const key = transcriptionKey(media);
            let row = transcriptionRowByKey.get(key);
            if (row && row === cursor) {
                cursor = cursor.nextElementSibling;
                return;
            }
            if (!row) {
                row = buildTranscriptionRow(media)[0];
                transcriptionRowByKey.set(key, row);
            }
            container.insertBefore(row, cursor);
        });

        // Sentinela da rolagem. observe() de novo força uma avaliação: se o
        // sentinela continuar visível após um bloco curto, o próximo é pedido.
        transcriptionListObserver.disconnect();
        const remaining = filteredTranscriptionMedia.length - transcriptionRenderedCount;
        if (remaining > 0) {
            const sentinel = $(`
                <div class="yd-list-sentinel">Mais ${remaining} ${remaining === 1 ? 'mídia' : 'mídias'} ao rolar…</div>
            `)[0];
            container.append(sentinel);
            transcriptionListObserver.observe(sentinel);
        }
    }

    const transcriptionListObserver = new IntersectionObserver((entries) => {
        if (!entries.some(entry => entry.isIntersecting)) return;
        if (transcriptionRenderedCount >= filteredTranscriptionMedia.length) return;
        transcriptionRenderedCount = Math.min(
            filteredTranscriptionMedia.length,
            transcriptionRenderedCount + TRANSCRIPTION_BLOCK_SIZE
        );
        syncTranscriptionRows(document.getElementById('transcriptionMediaList'));
        updateTranscriptionToolbar();
    }, { root: document.getElementById('transcriptionMediaList'), rootMargin: '300px 0px' });

    // Âncora = linhas a partir da primeira visível; se ela sair da lista (ex.:
    // concluiu com o filtro "Não" ativo), vale a próxima que continuar nela.
    function captureTranscriptionScroll(container) {
        const top = container.getBoundingClientRect().top;
        const candidates = [];
        transcriptionRowByKey.forEach((row, key) => {
            const rect = row.getBoundingClientRect();
            if (rect.bottom > top) candidates.push({ key, offset: rect.top - top });
        });
        candidates.sort((a, b) => a.offset - b.offset);
        return { scrollTop: container.scrollTop, candidates };
    }

    function restoreTranscriptionScroll(container, anchor) {
        if (!anchor.scrollTop) return;  // no topo, continua no topo
        container.scrollTop = anchor.scrollTop;
        const found = anchor.candidates.find(c => transcriptionRowByKey.has(c.key));
        if (!found) return;
        const row = transcriptionRowByKey.get(found.key);
        const offset = row.getBoundingClientRect().top - container.getBoundingClientRect().top;
        container.scrollTop += offset - found.offset;
    }

    function renderTranscriptionEmptyState(base, term) {
        const container = $('#transcriptionMediaList');
        if (base === null) {
            container.html(`
                <div class="yd-empty-state">
                    <div class="spinner-border text-danger mb-3" role="status"><span class="visually-hidden">Buscando...</span></div>
                    <p class="mb-0">Buscando "${escapeHtml(term)}" nas transcrições...</p>
                </div>
            `);
            return;
        }
        if (!currentTranscriptionMedia.length) {
            container.html(`
                <div class="yd-empty-state">
                    <i class="bi bi-collection yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Nenhuma mídia encontrada</p>
                    <p class="yd-empty-state__desc">Faça downloads para que eles apareçam aqui</p>
                </div>
            `);
            return;
        }
        const hasFilters = transcribedFilter !== 'all' || transcriptionTypeFilter !== 'all' || !!transcriptionCategoryFilter;
        const title = hasFilters
            ? `Nenhuma mídia com estes filtros${term ? ` para "${escapeHtml(term)}"` : ''}`
            : `Nenhum resultado para "${escapeHtml(term)}"`;
        container.html(`
            <div class="yd-empty-state">
                <i class="bi ${hasFilters ? 'bi-funnel' : 'bi-search'} yd-empty-state__icon"></i>
                <p class="yd-empty-state__title">${title}</p>
                <p class="yd-empty-state__desc">${hasFilters
                    ? 'Altere os filtros de tipo, categoria ou "Transcrito" para ver as demais mídias.'
                    : 'Tente outra palavra ou alterne o modo de busca (Título/Conteúdo).'}</p>
                <div class="d-flex gap-2 justify-content-center flex-wrap mt-2">
                    ${hasFilters ? `
                    <button type="button" class="btn btn-sm btn-outline-secondary" data-tx-empty="filters">
                        <i class="bi bi-funnel me-1"></i>Limpar filtros
                    </button>` : ''}
                    ${term ? `
                    <button type="button" class="btn btn-sm btn-outline-secondary" data-tx-empty="search">
                        <i class="bi bi-x-lg me-1"></i>Limpar busca
                    </button>` : ''}
                </div>
            </div>
        `);
    }

    function buildTranscriptionRow(media) {
        const isAudio = media.mediaType === 'audio';
        const icon = isAudio ? 'bi-music-note-beamed' : 'bi-camera-video';
        const typeBadge = isAudio ?
            '<span class="yd-badge yd-badge--audio"><i class="bi bi-music-note me-1"></i>Áudio</span>' :
            '<span class="yd-badge yd-badge--video"><i class="bi bi-camera-video me-1"></i>Vídeo</span>';
        const key = transcriptionKey(media);
        const title = media.title || media.name || String(media.id);
        const snippetData = transcriptionSearchMode === 'content' && transcriptionViewTerm.length >= 2
            ? transcriptionContentResult?.snippets.get(key)
            : null;
        const snippetHtml = snippetData
            ? `<div class="yd-search-snippet" title="Trecho com a ocorrência (${Number(snippetData.match_count) || 0} no total)">${safeSnippetHtml(snippetData.snippet)}</div>`
            : '';

        // A linha não é role="button": isso esconderia checkbox, ações e motivo
        // da falha dos leitores de tela. O título é o botão de reprodução.
        const item = $(`
            <div class="yd-media-item yd-clickable yd-transcription-row" data-id="${escapeHtml(media.id)}" data-type="${media.mediaType}">
                <div class="yd-transcription-row__inner">
                    <label class="yd-transcription-row__select" title="Selecionar">
                        <input type="checkbox" class="form-check-input js-tx-select" aria-label="Selecionar ${escapeHtml(title)}" ${selectedTranscriptions.has(key) ? 'checked' : ''}>
                    </label>
                    <div class="yd-media-thumb ${isAudio ? 'yd-media-thumb--audio' : 'yd-media-thumb--video'}">
                        <i class="bi ${icon}"></i>
                    </div>
                    <div class="yd-transcription-row__body">
                        <h6 class="yd-media-title text-truncate">
                            <button type="button" class="yd-transcription-row__play js-tx-play" title="${isAudio ? 'Reproduzir áudio' : 'Reproduzir vídeo'}: ${escapeHtml(title)}">${highlightText(title, transcriptionViewTerm)}</button>
                        </h6>
                        <div class="yd-media-meta">
                            ${typeBadge}
                            <span class="ms-2"><i class="bi bi-hdd me-1"></i>${formatFileSize(media.filesize)}</span>
                            <span class="ms-2"><i class="bi bi-calendar me-1"></i>${formatDate(media.modified_date)}</span>
                        </div>
                        ${mediaCategoryChipsHtml(media.mediaType, media.id)}
                        <div class="yd-transcription-error js-tx-error" hidden></div>
                        ${snippetHtml}
                    </div>
                    <div class="yd-action-group">
                        <span class="js-tx-status"></span>
                        ${mediaLibraryButtonsHtml()}
                        <span class="yd-transcription-row__actions js-tx-actions"></span>
                    </div>
                </div>
            </div>
        `);
        bindMediaLibraryButtons(item, media.mediaType, media, 'transcription');
        patchTranscriptionRow(item, media);
        return item;
    }

    // Aplica à linha tudo o que depende do status, sem recriá-la.
    function patchTranscriptionRow($row, media) {
        const status = media.transcription_status;
        const active = isTranscriptionActive(media);
        const busy = submittingTranscriptions.has(transcriptionKey(media));
        const ended = status === 'ended';
        const failed = status === 'error';

        $row.find('.js-tx-status').html(getTranscriptionStatusBadge(status));
        $row.find('.js-tx-error').prop('hidden', !failed).html(failed
            ? `<i class="bi bi-exclamation-triangle me-1" aria-hidden="true"></i><span><strong>Motivo da falha:</strong> ${escapeHtml(media.transcription_error || 'Motivo não registrado')}</span>`
            : '');

        const startLabel = ended ? 'Transcrever novamente' : failed ? 'Tentar novamente' : 'Transcrever';
        const startIcon = ended || failed ? 'bi-arrow-repeat' : 'bi-file-text';
        const startClass = ended ? 'btn-outline-secondary' : failed ? 'btn-danger yd-action-btn--text' : 'btn-danger';
        const deleteLabel = active ? 'Cancelar Transcrição' : 'Excluir Transcrição';

        const $actions = $row.find('.js-tx-actions');
        const focused = $actions[0].contains(document.activeElement)
            ? document.activeElement.getAttribute('data-tx-action')
            : null;
        $actions.html(`
            <button type="button" class="btn btn-sm btn-outline-info yd-action-btn view-transcription-btn" data-tx-action="view"
                    title="Ver Transcrição" aria-label="Ver Transcrição" ${ended ? '' : 'disabled'}>
                <i class="bi bi-eye"></i>
            </button>
            ${ended ? `
            <button type="button" class="btn btn-sm btn-outline-secondary yd-action-btn" data-tx-action="download"
                    title="Baixar transcrição (.md)" aria-label="Baixar transcrição (.md)">
                <i class="bi bi-download"></i>
            </button>` : ''}
            <button type="button" class="btn btn-sm ${startClass} yd-action-btn start-transcription-btn" data-tx-action="start"
                    title="${startLabel}" aria-label="${startLabel}" ${active || busy ? 'disabled' : ''}>
                <i class="bi ${startIcon}"></i>${failed ? `<span>${startLabel}</span>` : ''}
            </button>
            <button type="button" class="btn btn-sm btn-outline-danger yd-action-btn delete-transcription-btn" data-tx-action="delete"
                    title="${deleteLabel}" aria-label="${deleteLabel}" ${ended || active ? '' : 'disabled'}>
                <i class="bi bi-trash"></i>
            </button>
        `);
        if (focused) {
            const next = $actions.find(`[data-tx-action="${focused}"]:enabled`)[0]
                || $actions.find('button:enabled')[0]
                || $row.find('.js-tx-select')[0];
            next.focus({ preventScroll: true });
        }
    }

    function getTranscriptionStatusBadge(status) {
        const badges = {
            'ended': '<span class="yd-badge yd-badge--transcribed"><i class="bi bi-check-circle me-1"></i>Transcrito</span>',
            'queued': '<span class="yd-badge yd-badge--processing"><i class="bi bi-clock-history me-1"></i>Aguardando</span>',
            'started': '<span class="yd-badge yd-badge--processing"><i class="bi bi-hourglass-split me-1"></i>Em andamento</span>',
            'error': '<span class="yd-badge yd-badge--error"><i class="bi bi-x-circle me-1"></i>Falhou</span>',
            'none': '<span class="yd-badge yd-badge--not-transcribed"><i class="bi bi-dash-circle me-1"></i>Não transcrito</span>'
        };
        return badges[status] || badges['none'];
    }

    // Atualiza cache e linha (se desenhada). Não refaz a lista: quem chama
    // termina com refreshTranscriptionView({ keepScroll: true }).
    function setTranscriptionStatus(media, status, error = null) {
        media.transcription_status = status;
        media.transcription_error = status === 'error' ? error : null;
        patchTranscriptionRowOf(media);
    }

    function patchTranscriptionRowOf(media) {
        const row = transcriptionRowByKey.get(transcriptionKey(media));
        if (row) patchTranscriptionRow($(row), media);
    }

    // --- Ações das linhas (delegadas: a lista é desenhada em blocos) ---

    function transcriptionMediaOf(element) {
        const row = element.closest('.yd-transcription-row');
        return row ? transcriptionByKey.get(`${row.dataset.id}|${row.dataset.type}`) : undefined;
    }

    $('#transcriptionMediaList')
        .on('change', '.js-tx-select', function() {
            const media = transcriptionMediaOf(this);
            if (!media) return;
            if (this.checked) selectedTranscriptions.add(transcriptionKey(media));
            else selectedTranscriptions.delete(transcriptionKey(media));
            updateTranscriptionToolbar();
        })
        .on('click', '[data-tx-action]', function(e) {
            // A ação recria os botões; sem isto o clique chegaria à linha com o
            // alvo já fora do DOM e dispararia a reprodução.
            e.stopPropagation();
            const media = transcriptionMediaOf(this);
            if (!media) return;
            const action = this.getAttribute('data-tx-action');
            if (action === 'view') {
                viewTranscription(media.id, media.title || media.name, media.name, media.mediaType);
            } else if (action === 'download') {
                downloadTranscriptionOf(media, this);
            } else if (action === 'start') {
                if (media.transcription_status === 'ended') confirmRetranscription(media);
                else startTranscription(media);
            } else if (action === 'delete') {
                confirmDeleteTranscription(media.id, media.title || media.name, media.transcription_status, media.mediaType);
            }
        })
        .on('click', '[data-tx-empty]', function() {
            if (this.getAttribute('data-tx-empty') === 'search') {
                $('#searchTranscriptionInput').val('').trigger('input').trigger('focus');
                return;
            }
            transcribedFilter = 'all';
            transcriptionTypeFilter = 'all';
            transcriptionCategoryFilter = '';
            $('#transcribedFilterAll, #transcriptionTypeAll').prop('checked', true);
            $('#transcriptionCategoryFilter').val('');
            refreshTranscriptionView();
        })
        // Click no corpo do item → troca para a aba correspondente e reproduz.
        .on('click', '.yd-transcription-row', function(e) {
            if (e.target.closest('.yd-action-group, .yd-transcription-row__select, .yd-transcription-error')) return;
            const media = transcriptionMediaOf(this);
            if (media) playFromTranscriptionItem(media);
        });

    // --- Seleção, lote e .zip ---

    function selectedTranscriptionMedia() {
        return Array.from(selectedTranscriptions, key => transcriptionByKey.get(key)).filter(Boolean);
    }

    // .zip: selecionadas já transcritas; sem seleção, todas as filtradas transcritas.
    function transcriptionZipItems() {
        const source = selectedTranscriptions.size ? selectedTranscriptionMedia() : filteredTranscriptionMedia;
        return source.filter(m => m.transcription_status === 'ended');
    }

    function updateTranscriptionToolbar() {
        const total = filteredTranscriptionMedia.length;
        const selectedInView = filteredTranscriptionMedia
            .filter(m => selectedTranscriptions.has(transcriptionKey(m))).length;
        const selected = selectedTranscriptions.size;
        const hidden = selected - selectedInView;
        const eligible = selectedTranscriptionMedia().filter(canTranscribe).length;
        const zip = transcriptionZipItems().length;

        $('#transcriptionSelectAll')
            .prop('disabled', !total)
            .prop('checked', total > 0 && selectedInView === total)
            .prop('indeterminate', selectedInView > 0 && selectedInView < total);
        $('#transcriptionSelectAllCount').text(`(${total})`);
        $('#transcriptionSelectionInfo').text(selected
            ? `${selected} ${selected === 1 ? 'selecionada' : 'selecionadas'}${hidden ? ` (${hidden} fora do filtro)` : ''}`
            : '');
        $('#clearTranscriptionSelectionBtn').toggleClass('d-none', !selected);
        $('#transcribeSelectedCount').text(`(${eligible})`);
        $('#transcribeSelectedBtn').prop('disabled', !eligible || transcriptionBatchBusy);
        $('#downloadZipCount').text(`(${zip})`);
        const queued = queuedTranscriptions().length;
        $('#cancelQueueCount').text(`(${queued})`);
        $('#cancelTranscriptionQueueBtn')
            .toggleClass('d-none', !queued && !transcriptionCancelBusy)
            .prop('disabled', transcriptionCancelBusy || transcriptionBatchBusy);
        $('#downloadTranscriptionsZipBtn')
            .prop('disabled', !zip || transcriptionDownloadBusy)
            .attr('title', selected
                ? 'Baixar as transcrições das mídias selecionadas'
                : 'Baixar as transcrições de todas as mídias filtradas');
        $('#transcriptionShownInfo').text(total ? `${transcriptionRenderedCount} de ${total} na tela` : '');
    }

    function syncTranscriptionCheckboxes() {
        transcriptionRowByKey.forEach((row, key) => {
            $(row).find('.js-tx-select').prop('checked', selectedTranscriptions.has(key));
        });
        updateTranscriptionToolbar();
    }

    $('#transcriptionSelectAll').on('change', function() {
        filteredTranscriptionMedia.forEach(media => {
            if (this.checked) selectedTranscriptions.add(transcriptionKey(media));
            else selectedTranscriptions.delete(transcriptionKey(media));
        });
        syncTranscriptionCheckboxes();
    });

    $('#clearTranscriptionSelectionBtn').on('click', () => {
        selectedTranscriptions.clear();
        syncTranscriptionCheckboxes();
        $('#transcriptionSelectAll').trigger('focus');
    });

    const transcribeConfirmModalEl = document.getElementById('transcribeConfirmModal');
    const transcribeConfirmModal = new bootstrap.Modal(transcribeConfirmModalEl);
    let pendingTranscribeConfirm = null;

    function openTranscribeConfirm({ title, bodyHtml, confirmLabel, onConfirm }) {
        pendingTranscribeConfirm = onConfirm;
        $('#transcribeConfirmTitle').text(title);
        $('#transcribeConfirmBody').html(bodyHtml);
        $('#transcribeConfirmProvider').text($('#transcriptionProvider option:selected').text());
        $('#transcribeConfirmLanguage').text($('#transcriptionLanguage option:selected').text());
        $('#transcribeConfirmBtnLabel').text(confirmLabel);
        transcribeConfirmModal.show();
    }

    $('#transcribeConfirmBtn').on('click', () => {
        const onConfirm = pendingTranscribeConfirm;
        pendingTranscribeConfirm = null;
        transcribeConfirmModal.hide();
        if (onConfirm) onConfirm();
    });
    transcribeConfirmModalEl.addEventListener('hidden.bs.modal', () => {
        pendingTranscribeConfirm = null;
    });

    function confirmRetranscription(media) {
        openTranscribeConfirm({
            title: 'Transcrever novamente',
            bodyHtml: `
                <p class="fw-bold mb-2 text-break">${escapeHtml(media.title || media.name || media.id)}</p>
                <p class="mb-0">A transcrição atual será substituída quando a nova terminar. Até lá, o texto atual é mantido.</p>
            `,
            confirmLabel: 'Transcrever novamente',
            onConfirm: () => startTranscription(media, { overwrite: true }),
        });
    }

    $('#transcribeSelectedBtn').on('click', () => {
        const chosen = selectedTranscriptionMedia();
        const eligible = chosen.filter(canTranscribe);
        if (!eligible.length) return;
        const n = eligible.length;
        const ignored = chosen.length - n;
        const inView = new Set(filteredTranscriptionMedia.map(transcriptionKey));
        const hidden = eligible.filter(m => !inView.has(transcriptionKey(m))).length;
        openTranscribeConfirm({
            title: 'Transcrever selecionadas',
            bodyHtml: `
                <p class="mb-2"><strong>${n} ${n === 1 ? 'mídia será enviada' : 'mídias serão enviadas'}</strong> para a fila de transcrição.</p>
                ${ignored ? `<p class="small text-body-secondary mb-1">${ignored} ${ignored === 1 ? 'selecionada fica' : 'selecionadas ficam'} de fora por já ${ignored === 1 ? 'estar transcrita ou na fila' : 'estarem transcritas ou na fila'}.</p>` : ''}
                ${hidden ? `<p class="small text-body-secondary mb-0">${hidden} ${hidden === 1 ? 'está' : 'estão'} fora do filtro atual.</p>` : ''}
            `,
            confirmLabel: `Transcrever ${n}`,
            onConfirm: () => transcribeBatch(eligible.map(transcriptionKey)),
        });
    });

    // --- Cancelar fila ---

    // A fila inteira, não só o que está no filtro.
    function queuedTranscriptions() {
        return currentTranscriptionMedia.filter(m => m.transcription_status === 'queued');
    }

    const cancelQueueModalEl = document.getElementById('cancelQueueModal');
    const cancelQueueModal = new bootstrap.Modal(cancelQueueModalEl);

    $('#cancelTranscriptionQueueBtn').on('click', () => {
        const n = queuedTranscriptions().length;
        if (!n) return;
        $('#cancelQueueSummary').text(n === 1
            ? '1 item que aguarda na fila será cancelado.'
            : `${n} itens que aguardam na fila serão cancelados.`);
        cancelQueueModal.show();
    });

    $('#confirmCancelQueueBtn').on('click', () => {
        cancelQueueModal.hide();
        cancelTranscriptionQueue();
    });

    async function cancelTranscriptionQueue() {
        if (transcriptionCancelBusy) return;
        const $btn = $('#cancelTranscriptionQueueBtn');
        // Uma retranscrição cancelada volta a "ended" e pareceria concluída. As que
        // já começaram seguem ativas na recarga e continuam sendo acompanhadas.
        queuedTranscriptions().map(transcriptionKey)
            .filter(key => retranscribingKeys.has(key))
            .forEach(key => cancelledRetranscriptions.add(key));
        transcriptionCancelBusy = true;
        setButtonBusy($btn, true);
        updateTranscriptionToolbar();
        try {
            const response = await libraryRequest('POST', '/transcription/queue/cancel');
            const n = Number(response?.cancelled) || 0;
            transcriptionNotice = n === 0 ? 'Nenhum item cancelado: a fila já tinha andado'
                : n === 1 ? '1 item cancelado da fila' : `${n} itens cancelados da fila`;
        } catch (error) {
            console.error('Error cancelling transcription queue:', error);
            if (error.status === 401) authenticate();
            showToast(apiErrorMessage(error, 'Erro ao cancelar a fila de transcrição'), 'error');
        }
        transcriptionMutationSeq++;
        transcriptionCancelBusy = false;
        setButtonBusy($btn, false);
        updateTranscriptionToolbar();
        await loadTranscriptionMediaList();
        // O botão some com a fila vazia: não deixa o foco do teclado perdido.
        if ($btn.hasClass('d-none') && (document.activeElement === document.body || document.activeElement === $btn[0])) {
            $('#transcriptionSelectAll').trigger('focus');
        }
    }

    function setButtonBusy($btn, busy) {
        $btn.attr('aria-busy', busy ? 'true' : null);
        $btn.find('.bi').toggleClass('d-none', busy);
        $btn.find('.spinner-border').remove();
        if (busy) $btn.prepend('<span class="spinner-border spinner-border-sm" aria-hidden="true"></span>');
    }

    async function transcribeBatch(keys) {
        // O status pode ter mudado com o modal aberto.
        const medias = keys.map(key => transcriptionByKey.get(key)).filter(m => m && canTranscribe(m));
        if (!medias.length) {
            showToast('Nenhuma das selecionadas precisa de transcrição', 'info');
            return;
        }
        const provider = $('#transcriptionProvider').val();
        const language = $('#transcriptionLanguage').val();
        const result = { submitted: [], skipped: [], failed: [] };

        transcriptionBatchBusy = true;
        setButtonBusy($('#transcribeSelectedBtn'), true);
        $('#transcriptionBatchResult').addClass('d-none');
        medias.forEach(media => {
            submittingTranscriptions.add(transcriptionKey(media));
            patchTranscriptionRowOf(media);
        });
        updateTranscriptionToolbar();

        for (let i = 0; i < medias.length; i += TRANSCRIPTION_BATCH_LIMIT) {
            const items = medias.slice(i, i + TRANSCRIPTION_BATCH_LIMIT)
                .map(m => ({ file_id: m.id, media_type: m.mediaType }));
            try {
                const response = await libraryRequest('POST', '/audio/transcribe/batch', { items, provider, language });
                result.submitted.push(...(response.submitted || []));
                result.skipped.push(...(response.skipped || []));
                result.failed.push(...(response.failed || []));
            } catch (error) {
                console.error('Error transcribing batch:', error);
                const detail = apiErrorMessage(error, 'Erro ao enviar o lote');
                result.failed.push(...items.map(item => ({ ...item, detail })));
            }
        }

        transcriptionMutationSeq++;
        const keyOf = (item) => `${item.file_id}|${item.media_type}`;
        if (!transcriptionBatch) transcriptionBatch = { pending: new Set(), ended: 0, failed: 0 };
        medias.forEach(media => submittingTranscriptions.delete(transcriptionKey(media)));
        result.submitted.forEach(item => {
            const media = transcriptionByKey.get(keyOf(item));
            selectedTranscriptions.delete(keyOf(item));
            if (!media) return;
            media.transcription_status = 'queued';
            media.transcription_error = null;
            transcriptionBatch.pending.add(keyOf(item));
        });
        result.skipped.forEach(item => selectedTranscriptions.delete(keyOf(item)));
        if (!transcriptionBatch.pending.size) transcriptionBatch = null;
        medias.forEach(media => {
            const current = transcriptionByKey.get(transcriptionKey(media));
            if (current) patchTranscriptionRowOf(current);
        });

        transcriptionBatchBusy = false;
        setButtonBusy($('#transcribeSelectedBtn'), false);
        syncTranscriptionCheckboxes();
        refreshTranscriptionView({ keepScroll: true });
        showTranscriptionBatchResult(result);
        startTranscriptionStatusPoller();
        // Puladas e falhas: o servidor pode ter um status que o cache não tem.
        if (result.skipped.length || result.failed.length) loadTranscriptionMediaList();
    }

    function showTranscriptionBatchResult({ submitted, skipped, failed }) {
        const nameOf = (item) => {
            const media = transcriptionByKey.get(`${item.file_id}|${item.media_type}`);
            return media ? (media.title || media.name || media.id) : item.file_id;
        };
        const $box = $('#transcriptionBatchResult')
            .removeClass('d-none alert-success alert-warning alert-danger')
            .addClass(!failed.length ? 'alert-success' : submitted.length ? 'alert-warning' : 'alert-danger');
        $box.find('.js-tx-batch-text').html(`
            <strong>Lote enviado.</strong>
            Enviadas: ${submitted.length} · Puladas: ${skipped.length} · Falhas: ${failed.length}
            ${failed.length ? `
            <details class="mt-1">
                <summary>Ver falhas</summary>
                <ul class="mb-0 mt-1 yd-batch-failures">
                    ${failed.map(item => `<li>${escapeHtml(nameOf(item))}: ${escapeHtml(item.detail || 'Motivo não registrado')}</li>`).join('')}
                </ul>
            </details>` : ''}
        `);
    }

    $('#transcriptionBatchResultClose').on('click', () => {
        $('#transcriptionBatchResult').addClass('d-none');
        $('#transcriptionSelectAll').trigger('focus');
    });

    $('#downloadTranscriptionsZipBtn').on('click', async () => {
        if (transcriptionDownloadBusy) return;
        const items = transcriptionZipItems().map(m => ({ file_id: m.id, media_type: m.mediaType }));
        if (!items.length) return;
        const $btn = $('#downloadTranscriptionsZipBtn');
        transcriptionDownloadBusy = true;
        setButtonBusy($btn, true);
        updateTranscriptionToolbar();
        try {
            for (let i = 0; i < items.length; i += TRANSCRIPTION_BATCH_LIMIT) {
                const response = await fetch(`${API_BASE_URL}/transcription/download`, {
                    method: 'POST',
                    headers: getAuthHeaders(),
                    body: JSON.stringify({ items: items.slice(i, i + TRANSCRIPTION_BATCH_LIMIT) })
                });
                if (!response.ok) {
                    const error = new Error(`HTTP ${response.status}`);
                    error.status = response.status;
                    throw error;
                }
                const part = i / TRANSCRIPTION_BATCH_LIMIT + 1;
                saveBlob(await response.blob(), part > 1 ? `transcricoes-${part}.zip` : 'transcricoes.zip');
            }
            showToast('Download iniciado!', 'success');
        } catch (error) {
            console.error('Error downloading transcriptions:', error);
            if (error.status === 401) authenticate();
            showToast(error.status === 404
                ? 'Nenhum arquivo de transcrição foi encontrado para estas mídias'
                : 'Erro ao baixar as transcrições', 'error');
        } finally {
            transcriptionDownloadBusy = false;
            setButtonBusy($btn, false);
            updateTranscriptionToolbar();
        }
    });

    async function startTranscription(media, { overwrite = false } = {}) {
        if (!authToken) {
            showToast('Não autenticado', 'error');
            return;
        }
        const key = transcriptionKey(media);
        if (submittingTranscriptions.has(key)) return;

        // Envio NÃO-bloqueante: só o botão do item é desabilitado, sem modal de
        // loading nem recarga da lista, para dar para enfileirar vários em sequência.
        submittingTranscriptions.add(key);
        patchTranscriptionRowOf(media);
        updateTranscriptionToolbar();

        const body = {
            file_id: media.id,
            media_type: media.mediaType,
            provider: $('#transcriptionProvider').val(),
            language: $('#transcriptionLanguage').val()
        };
        if (overwrite) body.overwrite = true;

        let alreadyExists = false;
        try {
            const response = await libraryRequest('POST', '/audio/transcribe', body);
            alreadyExists = response.status === 'success';
            // A lista pode ter sido recarregada durante o envio.
            const current = transcriptionByKey.get(key) || media;
            transcriptionMutationSeq++;
            submittingTranscriptions.delete(key);
            if (alreadyExists) {
                setTranscriptionStatus(current, 'ended');
                showToast('Transcrição já existe para este arquivo.', 'info');
            } else {
                if (overwrite) retranscribingKeys.add(key);
                setTranscriptionStatus(current, 'queued');
                showToast('Adicionado à fila de transcrição.', 'success');
            }
        } catch (error) {
            console.error('Error starting transcription:', error);
            if (error.status === 401) authenticate();
            submittingTranscriptions.delete(key);
            patchTranscriptionRowOf(transcriptionByKey.get(key) || media);
            showToast(apiErrorMessage(error, 'Erro ao iniciar transcrição'), 'error');
        }
        refreshTranscriptionView({ keepScroll: true });
        startTranscriptionStatusPoller();
        if (alreadyExists) viewTranscription(media.id, media.title || media.name, media.name, media.mediaType);
    }

    // ========================================
    // Poller GLOBAL de status de transcrição
    // ========================================
    // UM único timer que, a cada ~4s, busca o status de TODOS os itens (áudios +
    // vídeos) e compara com o cache currentTranscriptionMedia, não com o DOM:
    // itens ainda não desenhados ou ocultos pelo filtro também são atualizados.
    // Linhas desenhadas são ajustadas IN-PLACE, sem piscar nem perder o scroll.
    const TRANSCRIPTION_POLL_INTERVAL_MS = 4000;
    const ACTIVE_TRANSCRIPTION_STATUSES = ['queued', 'started'];
    let transcriptionPollTimer = null;
    let transcriptionPollInFlight = false;

    // Há algum item ativo (Aguardando/Em andamento)? É o gatilho para iniciar e
    // a condição de parada do poller.
    function hasActiveTranscriptions() {
        return currentTranscriptionMedia.some(isTranscriptionActive);
    }

    async function pollTranscriptionStatusTick() {
        if (!authToken || !hasActiveTranscriptions()) {
            stopTranscriptionStatusPoller();
            return;
        }
        if (transcriptionPollInFlight) return;

        transcriptionPollInFlight = true;
        const loadSeq = transcriptionLoadSeq;
        const mutation = transcriptionMutationSeq;
        try {
            const [audioResponse, videoResponse] = await Promise.all([
                $.ajax({ url: `${API_BASE_URL}/audio/list`, method: 'GET', headers: getAuthHeaders() }),
                $.ajax({ url: `${API_BASE_URL}/video/list-downloads`, method: 'GET', headers: getAuthHeaders() })
            ]);
            // Pedida antes de um envio/exclusão/recarga: o próximo tick resolve.
            if (transcriptionCancelBusy || loadSeq !== transcriptionLoadSeq || mutation !== transcriptionMutationSeq) return;

            // Mapa id|tipo -> mídia no servidor, a partir de ambas as listas.
            const serverByKey = new Map();
            (audioResponse.audio_files || []).forEach(a => serverByKey.set(`${a.id}|audio`, a));
            (videoResponse.videos || []).forEach(v => serverByKey.set(`${v.id}|video`, v));

            const finished = [];
            let changed = false;
            currentTranscriptionMedia.forEach(media => {
                const server = serverByKey.get(transcriptionKey(media));
                // Mídia apagada em outro lugar: sai da fila (senão o poller não
                // pararia); some da lista na próxima recarga.
                const status = server ? server.transcription_status
                    : isTranscriptionActive(media) ? 'none' : media.transcription_status;
                const error = server?.transcription_error || null;
                if (status === media.transcription_status
                    && (status !== 'error' || error === (media.transcription_error || null))) return;
                const wasActive = isTranscriptionActive(media);
                setTranscriptionStatus(media, status, error);
                changed = true;
                if (wasActive && !isTranscriptionActive(media)) finished.push(media);
            });

            if (changed) refreshTranscriptionView({ keepScroll: true });
            announceFinishedTranscriptions(finished);

            if (!hasActiveTranscriptions()) stopTranscriptionStatusPoller();
        } catch (error) {
            console.error('Error polling transcription status:', error);
            if (error.status === 401) {
                stopTranscriptionStatusPoller();
            }
        } finally {
            transcriptionPollInFlight = false;
        }
    }

    // Um toast por rodada (o elemento é único: vários se sobrescreveriam). Itens
    // de um lote só são anunciados juntos, quando o lote inteiro termina.
    function announceFinishedTranscriptions(finished) {
        const single = { ended: [], failed: [], redone: 0 };
        finished.forEach(media => {
            const key = transcriptionKey(media);
            const redone = retranscribingKeys.delete(key);
            const status = media.transcription_status;
            if (status === 'ended' && cancelledRetranscriptions.has(key)) {
                transcriptionBatch?.pending.delete(key);
                return;
            }
            if (status === 'ended' && isCurrentTranscription(media.id, media.mediaType)) reloadCurrentTranscriptionText();
            if (transcriptionBatch?.pending.delete(key)) {
                if (status === 'ended') transcriptionBatch.ended++;
                else if (status === 'error') transcriptionBatch.failed++;
                return;
            }
            if (status === 'ended' && redone) single.redone++;
            else if (status === 'ended') single.ended.push(media);
            else if (status === 'error') single.failed.push(media);
        });
        cancelledRetranscriptions.clear();

        const messages = transcriptionNotice ? [transcriptionNotice] : [];
        transcriptionNotice = '';
        const { ended, failed, redone } = single;
        if (ended.length) {
            messages.push(ended.length === 1 ? 'Transcrição concluída' : `${ended.length} transcrições concluídas`);
        }
        if (redone) {
            // Sem afirmar sucesso: se a nova versão falhar, o servidor volta o
            // item para "ended" com o texto antigo, igual a uma conclusão.
            messages.push(redone === 1 ? 'Retranscrição finalizada' : `${redone} retranscrições finalizadas`);
        }
        if (failed.length) {
            messages.push(failed.length === 1
                ? `Falha na transcrição de "${failed[0].title || failed[0].name || failed[0].id}"`
                : `${failed.length} transcrições falharam`);
        }
        let hasFailure = failed.length > 0;
        let hasSuccess = ended.length > 0;
        if (transcriptionBatch && !transcriptionBatch.pending.size) {
            const batch = transcriptionBatch;
            transcriptionBatch = null;
            if (batch.ended || batch.failed) {
                messages.push(`Lote encerrado: ${batch.ended} ${batch.ended === 1 ? 'concluída' : 'concluídas'}, ${batch.failed} com falha`);
                hasFailure = hasFailure || batch.failed > 0;
                hasSuccess = hasSuccess || batch.ended > 0;
            }
        }
        if (messages.length) {
            showToast(`${messages.join('. ')}.`, hasFailure ? (hasSuccess || redone ? 'warning' : 'error') : hasSuccess ? 'success' : 'info');
        }
    }

    // Singleton: limpa qualquer timer anterior antes de (re)iniciar.
    function startTranscriptionStatusPoller() {
        stopTranscriptionStatusPoller();
        if (!authToken || !isTranscriptionPaneActive() || !hasActiveTranscriptions()) return;
        transcriptionPollTimer = setInterval(pollTranscriptionStatusTick, TRANSCRIPTION_POLL_INTERVAL_MS);
    }

    function stopTranscriptionStatusPoller() {
        if (transcriptionPollTimer !== null) {
            clearInterval(transcriptionPollTimer);
            transcriptionPollTimer = null;
        }
    }

    // media_type sempre: áudio e vídeo podem ter o mesmo id.
    function transcriptionUrl(fileId, mediaType) {
        return `${API_BASE_URL}/audio/transcription/${encodeURIComponent(fileId)}?media_type=${mediaType}`;
    }

    function isCurrentTranscription(fileId, mediaType) {
        return currentTranscriptionId === fileId && currentTranscriptionType === mediaType;
    }

    async function fetchTranscriptionText(fileId, mediaType) {
        const response = await fetch(transcriptionUrl(fileId, mediaType), {
            headers: { 'Authorization': `Bearer ${authToken}` }
        });
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        return response.text();
    }

    // Texto do visualizador ficou velho (retranscrito): troca sem abrir o modal.
    async function reloadCurrentTranscriptionText() {
        const fileId = currentTranscriptionId;
        const mediaType = currentTranscriptionType;
        try {
            const text = await fetchTranscriptionText(fileId, mediaType);
            if (!isCurrentTranscription(fileId, mediaType)) return;
            currentTranscription = text;
            $('#transcriptionContent, #transcriptionModalContent')
                .html(`<pre class="transcription-text mb-0">${escapeHtml(text)}</pre>`);
        } catch (error) {
            console.warn('Could not reload transcription text:', error);
        }
    }

    async function viewTranscription(fileId, title, fileName, mediaType) {
        if (!authToken) {
            showToast('Não autenticado', 'error');
            return;
        }

        try {
            showLoading('Carregando transcrição...');

            const text = await fetchTranscriptionText(fileId, mediaType);
            currentTranscription = text;
            currentTranscriptionId = fileId;
            currentTranscriptionType = mediaType;
            currentTranscriptionFileName = fileName || title || '';

            hideLoading();

            // Update transcription pane
            $('#currentTranscriptionTitle').text(title || fileId);
            $('#transcriptionContent').html(`<pre class="transcription-text mb-0">${escapeHtml(text)}</pre>`);
            $('#copyTranscriptionBtn').prop('disabled', false);
            $('#downloadTranscriptionBtn').prop('disabled', false);
            $('#deleteTranscriptionBtn').prop('disabled', false);

            // Also update modal
            $('#transcriptionModalLabel').html(`<i class="bi bi-file-text text-danger me-2"></i>${escapeHtml(title || 'Transcrição')}`);
            $('#transcriptionModalContent').html(`<pre class="transcription-text mb-0">${escapeHtml(text)}</pre>`);
            transcriptionModal.show();

        } catch (error) {
            hideLoading();
            console.error('Error loading transcription:', error);
            showToast('Erro ao carregar transcrição', 'error');
        }
    }

    function copyTranscription() {
        if (!currentTranscription) {
            showToast('Nenhuma transcrição para copiar', 'warning');
            return;
        }

        navigator.clipboard.writeText(currentTranscription).then(() => {
            showToast('Transcrição copiada para a área de transferência!', 'success');
        }).catch(err => {
            console.error('Error copying:', err);
            showToast('Erro ao copiar transcrição', 'error');
        });
    }

    // "Áudio: Exemplo — Parte 1.m4a" -> "audio-exemplo-parte-1"
    function slugifyFileName(fileName) {
        return String(fileName || '')
            .replace(/\.(m4a|mp3|mp4|webm|mkv|mov|opus|ogg|wav|aac|flac|md)$/i, '')
            .normalize('NFKD')
            .replace(/[\u0300-\u036f]/g, '')
            .normalize('NFC')
            .toLowerCase()
            .replace(/[^\p{L}\p{N}]+/gu, '-')
            .replace(/^-+|-+$/g, '');
    }

    function downloadTranscription() {
        if (!currentTranscription) {
            showToast('Nenhuma transcrição para baixar', 'warning');
            return;
        }

        saveTranscriptionMarkdown(currentTranscription, currentTranscriptionFileName, currentTranscriptionId);
        showToast('Download iniciado!', 'success');
    }

    function saveBlob(blob, fileName) {
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = fileName;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        // Revogar na hora pode abortar o download de arquivos grandes.
        setTimeout(() => URL.revokeObjectURL(url), 60000);
    }

    function saveTranscriptionMarkdown(text, fileName, fileId) {
        const slug = slugifyFileName(fileName) || `transcription_${fileId || 'unknown'}`;
        saveBlob(new Blob([text], { type: 'text/markdown' }), `${slug}.md`);
    }

    // Baixar direto da linha, sem abrir o visualizador.
    async function downloadTranscriptionOf(media, button) {
        const $btn = $(button).prop('disabled', true);
        try {
            const text = await fetchTranscriptionText(media.id, media.mediaType);
            saveTranscriptionMarkdown(text, media.name || media.title, media.id);
            showToast('Download iniciado!', 'success');
        } catch (error) {
            console.error('Error downloading transcription:', error);
            showToast('Erro ao baixar transcrição', 'error');
        } finally {
            $btn.prop('disabled', false);
        }
    }

    // Visualizador recolhível: recolhido por padrão, estado lembrado.
    (function initTranscriptionViewer() {
        const body = document.getElementById('transcriptionViewerBody');
        const $toggle = $('#transcriptionViewerToggle');
        let open = false;
        try {
            open = localStorage.getItem(TRANSCRIPTION_VIEWER_KEY) === '1';
        } catch (_) { /* armazenamento indisponível: fica recolhido */ }
        const sync = (isOpen) => {
            const label = isOpen ? 'Recolher visualizador' : 'Expandir visualizador';
            $toggle.attr({ 'aria-expanded': String(isOpen), 'aria-label': label, title: label });
        };
        const remember = (isOpen) => {
            sync(isOpen);
            try {
                localStorage.setItem(TRANSCRIPTION_VIEWER_KEY, isOpen ? '1' : '0');
            } catch (_) { /* só não lembra o estado */ }
        };
        body.classList.toggle('show', open);
        sync(open);
        body.addEventListener('show.bs.collapse', () => remember(true));
        body.addEventListener('hide.bs.collapse', () => remember(false));
    })();

    let pendingDeleteTranscriptionId = null;
    let pendingDeleteTranscriptionTitle = null;
    let pendingDeleteTranscriptionOptions = {};

    function confirmDeleteTranscription(fileId, title, status, mediaType) {
        pendingDeleteTranscriptionId = fileId;
        pendingDeleteTranscriptionTitle = title;
        const isCancel = ACTIVE_TRANSCRIPTION_STATUSES.includes(status);
        pendingDeleteTranscriptionOptions = { isCancel, mediaType };
        const label = isCancel ? 'Cancelar Transcrição' : 'Excluir Transcrição';
        $('#deleteItemTitle').text(`Transcrição de "${title}"`);
        $('#deleteModalLabel').html(`<i class="bi bi-exclamation-triangle-fill text-warning me-2"></i>${label}`);
        if (isCancel) {
            // O modal é compartilhado: os textos padrão voltam ao fechar.
            $('#deleteModalQuestion').text('Tem certeza que deseja cancelar:');
            $('#deleteModalHint').text('A mídia sai da fila. Se já existia uma transcrição anterior, ela é mantida.');
            $('#confirmDeleteLabel').text('Cancelar transcrição');
            $('#dismissDeleteLabel').text('Voltar');
        }
        deleteModal.show();
    }

    deleteModalEl.addEventListener('hidden.bs.modal', () => {
        $('#deleteModalQuestion').text('Tem certeza que deseja excluir:');
        $('#deleteModalHint').text('Esta ação não pode ser desfeita. O arquivo será removido permanentemente.');
        $('#confirmDeleteLabel').text('Excluir');
        $('#dismissDeleteLabel').text('Cancelar');
    });

    async function deleteTranscription(fileId, { isCancel, mediaType }) {
        if (!authToken) {
            showToast('Não autenticado', 'error');
            return;
        }

        try {
            showLoading(isCancel ? 'Cancelando transcrição...' : 'Excluindo transcrição...');

            const response = await $.ajax({
                url: transcriptionUrl(fileId, mediaType),
                method: 'DELETE',
                headers: getAuthHeaders()
            });

            hideLoading();
            // Ao cancelar, o servidor avisa se ela já tinha terminado.
            showToast(isCancel ? (response?.message || 'Transcrição cancelada') : 'Transcrição excluída com sucesso!', 'success');

            // Sai do acompanhamento: a recarga abaixo não deve anunciar conclusão.
            transcriptionMutationSeq++;
            currentTranscriptionMedia
                .filter(m => m.id === fileId && m.mediaType === mediaType)
                .forEach(media => {
                    const key = transcriptionKey(media);
                    retranscribingKeys.delete(key);
                    transcriptionBatch?.pending.delete(key);
                    setTranscriptionStatus(media, 'none');
                });

            // Limpa a visualização se era a transcrição atual
            if (!isCancel && isCurrentTranscription(fileId, mediaType)) {
                currentTranscription = null;
                currentTranscriptionId = null;
                currentTranscriptionType = null;
                $('#currentTranscriptionTitle').text('Selecione um item para ver a transcrição');
                $('#transcriptionContent').html(`
                    <div class="yd-empty-state">
                        <i class="bi bi-file-text yd-empty-state__icon"></i>
                        <p class="yd-empty-state__title">Nenhuma transcrição carregada</p>
                        <p class="yd-empty-state__desc">Selecione um áudio ou vídeo e clique em "Transcrever" para gerar a transcrição.</p>
                    </div>
                `);
                $('#copyTranscriptionBtn').prop('disabled', true);
                $('#downloadTranscriptionBtn').prop('disabled', true);
                $('#deleteTranscriptionBtn').prop('disabled', true);
            }

            // Recarrega a lista
            loadTranscriptionMediaList();

        } catch (error) {
            hideLoading();
            console.error('Error deleting transcription:', error);
            const message = apiErrorMessage(error, isCancel ? 'Erro ao cancelar transcrição' : 'Erro ao excluir transcrição');
            showToast(message, 'error');
        }
    }

    // ========================================
    // Album / music player
    // ========================================
    function formatAlbumTime(seconds) {
        if (!isFinite(seconds) || seconds < 0) return '0:00';
        const m = Math.floor(seconds / 60);
        const s = Math.floor(seconds % 60);
        return `${m}:${s.toString().padStart(2, '0')}`;
    }

    function albumCoverUrl(album, tracks) {
        const own = safeImageUrl(album && album.cover_url);
        if (own) return own;
        const first = (tracks || []).find(t => t.youtube_id) || (tracks || [])[0];
        if (first && first.youtube_id) {
            return youtubeThumbUrl(first.youtube_id);
        }
        return null;
    }

    function setCoverElement($el, url) {
        if (url) {
            $el.css('background-image', `url("${url}")`).empty();
        } else {
            $el.css('background-image', 'none').html('<i class="bi bi-music-note-beamed"></i>');
        }
    }

    function showAlbumsLibrary() {
        $('#albumsDetailView').addClass('d-none');
        $('#albumsLibraryView').removeClass('d-none');
        currentAlbum = null;
        $('#searchAlbumTracksInput').val('');
        syncClearButton(document.getElementById('searchAlbumTracksInput'));
    }

    function showAlbumDetail() {
        $('#albumsLibraryView').addClass('d-none');
        $('#albumsDetailView').removeClass('d-none');
        // Reset track search when opening a new album view
        $('#searchAlbumTracksInput').val('');
        const trackSearch = document.getElementById('searchAlbumTracksInput');
        if (trackSearch) syncClearButton(trackSearch);
        if (currentAlbum) {
            applyAlbumTrackSearch('');
        }
    }

    function switchToAlbumsTab() {
        const tab = document.getElementById('albums-tab');
        if (tab) {
            bootstrap.Tab.getOrCreateInstance(tab).show();
        }
    }

    async function loadAlbums() {
        if (!authToken) {
            await authenticate();
            return;
        }
        try {
            const response = await $.ajax({
                url: `${API_BASE_URL}/albums`,
                method: 'GET',
                headers: getAuthHeaders()
            });
            currentAlbums = response || [];
            applyAlbumSearch($('#searchAlbumsInput').val() || '');
            populateAddToAlbumSelect();
        } catch (error) {
            console.error('Error loading albums:', error);
            if (error.status === 401) {
                authenticate();
            } else {
                currentAlbums = [];
                applyAlbumSearch($('#searchAlbumsInput').val() || '');
                populateAddToAlbumSelect();
            }
        }
    }

    function applyAlbumSearch(searchTerm) {
        const term = (searchTerm || '').trim().toLowerCase();
        if (!term) {
            renderAlbumGrid(currentAlbums);
            return;
        }
        const filtered = currentAlbums.filter(album => {
            const fields = [
                album.name,
                album.artist,
                album.source_url,
                album.external_playlist_id,
                album.description,
            ];
            return fields.some(
                value => typeof value === 'string' && value.toLowerCase().includes(term)
            );
        });
        renderAlbumGrid(filtered, searchTerm);
    }

    function renderAlbumGrid(albums, searchTerm = '') {
        const container = $('#albumGrid');
        container.empty();

        if (!albums.length) {
            if (searchTerm) {
                container.html(`
                    <div class="yd-empty-state" style="grid-column: 1 / -1;">
                        <i class="bi bi-search yd-empty-state__icon"></i>
                        <p class="yd-empty-state__title">Nenhum resultado para "${escapeHtml(searchTerm)}"</p>
                        <p class="yd-empty-state__desc">Tente outra palavra ou limpe a busca.</p>
                        <button type="button" class="btn btn-sm btn-outline-secondary mt-2" data-clear-target="#searchAlbumsInput">
                            <i class="bi bi-x-lg me-1"></i>Limpar busca
                        </button>
                    </div>
                `);
                container.find('[data-clear-target]').on('click', () => {
                    $('#searchAlbumsInput').val('').trigger('input');
                });
                return;
            }
            container.html(`
                <div class="yd-empty-state" style="grid-column: 1 / -1;">
                    <i class="bi bi-disc yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Nenhum álbum ainda</p>
                    <p class="yd-empty-state__desc">Baixe uma playlist de áudio para criar um álbum</p>
                </div>
            `);
            return;
        }

        albums.forEach(album => {
            const cover = albumCoverUrl(album);
            const artist = album.artist || 'Vários';
            const tracks = Number(album.track_count) || 0;
            const titleHtml = searchTerm
                ? highlightText(album.name || '', searchTerm)
                : escapeHtml(album.name || '');
            const artistHtml = searchTerm
                ? highlightText(artist, searchTerm)
                : escapeHtml(artist);
            const card = $(`
                <button type="button" class="yd-album-card" data-id="${escapeHtml(album.id)}">
                    <div class="yd-album-cover yd-album-cover--card"></div>
                    <div class="yd-album-card__title" title="${escapeHtml(album.name)}">${titleHtml}</div>
                    <p class="yd-album-card__artist">${artistHtml}</p>
                    <p class="yd-album-card__meta">${tracks} faixa${tracks === 1 ? '' : 's'}</p>
                    ${folderCategorySummaryHtml(album.id, 2)}
                </button>
            `);
            setCoverElement(card.find('.yd-album-cover'), cover);
            card.on('click', () => openAlbumById(album.id));
            container.append(card);
        });
    }

    async function openAlbumById(folderId, opts = {}) {
        const { autoplay = false } = opts;
        if (!authToken) {
            await authenticate();
            return;
        }
        switchToAlbumsTab();
        try {
            let album = await $.ajax({
                url: `${API_BASE_URL}/albums/${folderId}`,
                method: 'GET',
                headers: getAuthHeaders()
            });
            currentAlbum = album;
            renderAlbumDetail(album);
            showAlbumDetail();
            album = await maybeAutoRefreshAlbumArtists(album);
            if (album && album.id === folderId) {
                currentAlbum = album;
                renderAlbumDetail(album);
            }
            if (autoplay) {
                playAlbumAll();
            }
        } catch (error) {
            console.error('Error opening album:', error);
            if (error.status === 401) {
                authenticate();
            } else if (error.status === 404) {
                // Pasta legada ainda não marcada como album: tenta itens da pasta
                try {
                    const items = await $.ajax({
                        url: `${API_BASE_URL}/folders/${folderId}/items`,
                        method: 'GET',
                        headers: getAuthHeaders()
                    });
                    const folder = await $.ajax({
                        url: `${API_BASE_URL}/folders/${folderId}`,
                        method: 'GET',
                        headers: getAuthHeaders()
                    });
                    currentAlbum = {
                        ...folder,
                        tracks: items.audios || [],
                        track_count: (items.audios || []).length,
                        ready_count: (items.audios || []).filter(a => a.download_status === 'ready').length
                    };
                    renderAlbumDetail(currentAlbum);
                    showAlbumDetail();
                    if (autoplay) playAlbumAll();
                } catch (e2) {
                    showToast('Álbum não encontrado', 'error');
                }
            } else {
                showToast('Erro ao abrir álbum', 'error');
            }
        }
    }

    function parseArtistFromTitle(title) {
        if (!title || typeof title !== 'string') return '';
        const t = title.trim();
        // "Artist - Title" / en-dash / em-dash
        const dashMatch = t.match(/^(.+?)\s+[-–—]\s+(.+)$/);
        if (dashMatch && dashMatch[1].trim() && dashMatch[2].trim() && dashMatch[1].trim().length <= 80) {
            return dashMatch[1].trim();
        }
        // YT Music style: "Title · Artist"
        const midDotMatch = t.match(/^(.+?)\s+[·•]\s+(.+)$/);
        if (midDotMatch && midDotMatch[2].trim() && midDotMatch[2].trim().length <= 80) {
            return midDotMatch[2].trim();
        }
        return '';
    }

    function resolveTrackListArtist(track) {
        if (track && typeof track.artist === 'string' && track.artist.trim()) {
            return track.artist.trim();
        }
        const fromTitle = parseArtistFromTitle((track && (track.title || track.name)) || '');
        // Do NOT fall back to album.artist (often playlist owner)
        return fromTitle || '';
    }

    function resolveAlbumDisplayArtist(album) {
        // Majority of track.artist only — never trust folder.artist (may be owner)
        const tracks = (album && album.tracks) || [];
        const counts = {};
        tracks.forEach(t => {
            if (t && typeof t.artist === 'string' && t.artist.trim()) {
                const a = t.artist.trim();
                counts[a] = (counts[a] || 0) + 1;
            }
        });
        const ranked = Object.entries(counts).sort((a, b) => b[1] - a[1]);
        if (!ranked.length) return 'Vários';
        // Unique majority ≥50%; ties → "Vários"
        if (ranked[0][1] * 2 >= tracks.length &&
            (ranked.length === 1 || ranked[1][1] !== ranked[0][1])) {
            return ranked[0][0];
        }
        return 'Vários';
    }

    function resolvePlayingArtist(track) {
        if (track && typeof track.artist === 'string' && track.artist.trim()) {
            return track.artist.trim();
        }
        const fromTitle = parseArtistFromTitle((track && (track.title || track.name)) || '');
        if (fromTitle) return fromTitle;
        // Never fall back to currentAlbum.artist (playlist owner bug)
        return 'Artista desconhecido';
    }

    async function refreshAlbumArtists(folderId, { silent = false } = {}) {
        if (!folderId || !authToken) return null;
        const $btn = $('#albumRefreshArtistsBtn');
        $btn.prop('disabled', true);
        if (!silent) {
            showToast('Atualizando artistas…', 'info');
        }
        try {
            const result = await $.ajax({
                url: `${API_BASE_URL}/albums/${folderId}/refresh-artists`,
                method: 'POST',
                headers: getAuthHeaders()
            });
            refreshedArtistsFor.add(folderId);
            if (!silent) {
                const n = (result && result.updated) || 0;
                showToast(
                    n > 0 ? `${n} artista(s) atualizado(s)` : 'Nenhum artista novo encontrado',
                    n > 0 ? 'success' : 'info'
                );
            }
            return result;
        } catch (error) {
            console.error('refresh-artists error:', error);
            if (error.status === 401) {
                authenticate();
            } else if (!silent) {
                showToast('Erro ao atualizar artistas', 'error');
            }
            return null;
        } finally {
            $btn.prop('disabled', false);
        }
    }

    async function maybeAutoRefreshAlbumArtists(album) {
        if (!album || !album.id) return album;
        if (refreshedArtistsFor.has(album.id)) return album;
        const tracks = album.tracks || [];
        const missing = tracks.some(
            t => t && t.download_status === 'ready' &&
                !(typeof t.artist === 'string' && t.artist.trim())
        );
        if (!missing) {
            refreshedArtistsFor.add(album.id);
            return album;
        }
        const result = await refreshAlbumArtists(album.id, { silent: true });
        if (!result) return album;
        try {
            const reloaded = await $.ajax({
                url: `${API_BASE_URL}/albums/${album.id}`,
                method: 'GET',
                headers: getAuthHeaders()
            });
            return reloaded;
        } catch (e) {
            return album;
        }
    }

    function renderAlbumDetail(album) {
        const tracks = album.tracks || [];
        const cover = albumCoverUrl(album, tracks);
        const artist = resolveAlbumDisplayArtist(album);
        const ready = album.ready_count != null
            ? album.ready_count
            : tracks.filter(t => t.download_status === 'ready').length;

        $('#albumDetailTitle').text(album.name || 'Álbum');
        $('#albumDetailArtist').text(artist);
        $('#albumDetailMeta').text(
            `${tracks.length} faixa${tracks.length === 1 ? '' : 's'}` +
            (ready < tracks.length ? ` · ${ready} pronta${ready === 1 ? '' : 's'}` : '')
        );
        const $albumCats = $('#albumDetailCategories').attr('data-cat-folder', album.id);
        const albumCatsInner = categorySummaryInner(folderCategorySummary[album.id], 10);
        $albumCats.html(albumCatsInner).prop('hidden', !albumCatsInner);
        setCoverElement($('#albumDetailCover'), cover);
        if (cover) {
            $('#albumHeroBackdrop').css('background-image', `url("${cover}")`);
        } else {
            $('#albumHeroBackdrop').css('background-image', 'none');
        }

        const canPlay = tracks.some(t => t.download_status === 'ready');
        $('#albumPlayAllBtn').prop('disabled', !canPlay);
        const errorCount = tracks.filter(t => t && t.download_status === 'error').length;
        $('#albumRemoveErrorsBtn').toggleClass('d-none', errorCount === 0);

        applyAlbumTrackSearch($('#searchAlbumTracksInput').val() || '');
    }

    function getAlbumErrorTracks() {
        const tracks = (currentAlbum && currentAlbum.tracks) || [];
        return tracks.filter(t => t && t.download_status === 'error' && t.id);
    }

    /** Re-fetch the open album without switching tabs or resetting search. */
    async function reloadCurrentAlbum() {
        if (!currentAlbum || !currentAlbum.id || !authToken) return;
        try {
            const album = await $.ajax({
                url: `${API_BASE_URL}/albums/${currentAlbum.id}`,
                method: 'GET',
                headers: getAuthHeaders()
            });
            currentAlbum = album;
            renderAlbumDetail(album);
        } catch (e) {
            console.error('reload album:', e);
        }
    }

    function confirmRemoveAlbumErrors() {
        const errors = getAlbumErrorTracks();
        if (!errors.length) return;
        pendingDeleteTranscriptionId = null;
        pendingDeleteTranscriptionTitle = null;
        pendingDeleteFolder = null;
        pendingDeleteItem = { ids: errors.map(t => t.id) };
        pendingDeleteType = 'album-errors';
        const n = errors.length;
        $('#deleteItemTitle').text(
            n === 1 ? '1 faixa com erro neste álbum' : `${n} faixas com erro neste álbum`
        );
        $('#deleteModalLabel').html('<i class="bi bi-exclamation-triangle-fill text-warning me-2"></i>Remover erros');
        deleteModal.show();
    }

    async function deleteAlbumErrorTracks(ids) {
        if (!authToken) {
            showToast('Não autenticado', 'error');
            return;
        }
        const allowed = new Set(getAlbumErrorTracks().map(t => t.id));
        const toDelete = (ids || []).filter(id => allowed.has(id));
        if (!toDelete.length) {
            showToast('Nenhuma faixa com erro', 'info');
            return;
        }

        showLoading(
            toDelete.length === 1
                ? 'Removendo faixa com erro...'
                : `Removendo ${toDelete.length} faixas com erro...`
        );
        let removed = 0;
        let failed = 0;
        try {
            for (const audioId of toDelete) {
                try {
                    await $.ajax({
                        url: `${API_BASE_URL}/audio/${audioId}`,
                        method: 'DELETE',
                        headers: getAuthHeaders(),
                        timeout: 30000
                    });
                    removed += 1;
                } catch (err) {
                    failed += 1;
                    console.error('Error deleting album error track:', err);
                }
            }
            await loadAudioList();
            await reloadCurrentAlbum();
            hideLoading();
            if (removed && !failed) {
                showToast(
                    removed === 1 ? '1 faixa com erro removida' : `${removed} faixas com erro removidas`,
                    'success'
                );
            } else if (removed && failed) {
                showToast(`${removed} removida(s), ${failed} falhou(ram)`, 'warning');
            } else {
                showToast('Não foi possível remover as faixas com erro', 'error');
            }
        } catch (error) {
            hideLoading();
            console.error('Error deleting album error tracks:', error);
            showToast(formatDeleteError(error, 'faixas com erro'), 'error');
        }
    }

    const ALBUM_TRACK_SORT_KEY = 'yd-album-track-sort';
    const ALBUM_TRACK_SORTS = new Set([
        'track',
        'plays-desc',
        'recent-desc',
        'title-asc',
        'title-desc',
        'date-desc',
        'date-asc',
        'artist-asc',
        'artist-desc',
        'size-desc',
        'size-asc',
    ]);

    function albumTrackSortMode() {
        const el = document.getElementById('albumTrackSort');
        if (el && ALBUM_TRACK_SORTS.has(el.value)) return el.value;
        return 'track';
    }

    function restoreAlbumTrackSort() {
        const el = document.getElementById('albumTrackSort');
        if (!el) return;
        let stored = null;
        try {
            stored = localStorage.getItem(ALBUM_TRACK_SORT_KEY);
        } catch (e) {
            stored = null;
        }
        if (stored && ALBUM_TRACK_SORTS.has(stored)) {
            el.value = stored;
        }
    }

    function persistAlbumTrackSort(mode) {
        if (!ALBUM_TRACK_SORTS.has(mode)) return;
        try {
            localStorage.setItem(ALBUM_TRACK_SORT_KEY, mode);
        } catch (e) {
            /* storage unavailable */
        }
    }

    function compareAlbumText(a, b) {
        return String(a || '').localeCompare(String(b || ''), 'pt', {
            sensitivity: 'base',
            numeric: true,
        });
    }

    function albumTrackTitle(track) {
        return (track && (track.title || track.name)) || '';
    }

    function compareAlbumTracks(a, b, mode) {
        const titleTie = compareAlbumText(albumTrackTitle(a), albumTrackTitle(b))
            || String((a && a.id) || '').localeCompare(String((b && b.id) || ''));

        if (mode === 'title-asc') return titleTie;
        if (mode === 'plays-desc' || mode === 'recent-desc') {
            return comparePlayStats(a, b, mode) || titleTie;
        }
        if (mode === 'title-desc') {
            const flipped = compareAlbumText(albumTrackTitle(b), albumTrackTitle(a));
            return flipped || titleTie;
        }

        if (mode === 'date-asc' || mode === 'date-desc') {
            const ad = Date.parse(a && a.created_date);
            const bd = Date.parse(b && b.created_date);
            const aOk = Number.isFinite(ad);
            const bOk = Number.isFinite(bd);
            if (aOk && bOk && ad !== bd) {
                return mode === 'date-asc' ? ad - bd : bd - ad;
            }
            if (aOk !== bOk) return aOk ? -1 : 1;
            return titleTie;
        }

        if (mode === 'artist-asc' || mode === 'artist-desc') {
            const aa = (a && a.artist && String(a.artist).trim()) || '';
            const bb = (b && b.artist && String(b.artist).trim()) || '';
            if (!aa && !bb) return titleTie;
            if (!aa) return 1;
            if (!bb) return -1;
            const cmp = compareAlbumText(aa, bb);
            if (cmp !== 0) return mode === 'artist-desc' ? -cmp : cmp;
            return titleTie;
        }

        if (mode === 'size-asc' || mode === 'size-desc') {
            const asize = Number(a && a.filesize);
            const bsize = Number(b && b.filesize);
            const aOk = Number.isFinite(asize) ? asize : 0;
            const bOk = Number.isFinite(bsize) ? bsize : 0;
            if (aOk !== bOk) return mode === 'size-asc' ? aOk - bOk : bOk - aOk;
            return titleTie;
        }

        const an = a && a.track_number != null ? Number(a.track_number) : NaN;
        const bn = b && b.track_number != null ? Number(b.track_number) : NaN;
        const aNum = Number.isFinite(an);
        const bNum = Number.isFinite(bn);
        if (aNum && bNum && an !== bn) return an - bn;
        if (aNum !== bNum) return aNum ? -1 : 1;
        return titleTie;
    }

    function orderedAlbumTracks(tracks) {
        return (tracks || []).slice().sort((a, b) => compareAlbumTracks(a, b, albumTrackSortMode()));
    }

    function applyAlbumTrackSearch(searchTerm) {
        const tracks = orderedAlbumTracks((currentAlbum && currentAlbum.tracks) || []);
        const term = (searchTerm || '').trim().toLowerCase();
        if (!term) {
            renderAlbumTrackList(tracks);
            return;
        }
        const filtered = tracks.filter(track => {
            const fields = [
                track.title,
                track.name,
                track.artist,
                track.url,
                track.youtube_id,
                track.external_id,
            ];
            const kw = track.keywords;
            if (Array.isArray(kw) && kw.some(k => typeof k === 'string' && k.toLowerCase().includes(term))) {
                return true;
            }
            if (typeof kw === 'string' && kw.toLowerCase().includes(term)) {
                return true;
            }
            return fields.some(
                value => typeof value === 'string' && value.toLowerCase().includes(term)
            );
        });
        renderAlbumTrackList(filtered, searchTerm);
    }

    function renderAlbumTrackList(tracks, searchTerm = '') {
        const list = $('#albumTrackList');
        list.empty();

        const allTracks = (currentAlbum && currentAlbum.tracks) || [];
        if (!allTracks.length) {
            list.html(`
                <div class="yd-empty-state">
                    <i class="bi bi-music-note-list yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Sem faixas</p>
                </div>
            `);
            return;
        }

        if (!tracks.length) {
            if (searchTerm) {
                list.html(`
                    <div class="yd-empty-state">
                        <i class="bi bi-search yd-empty-state__icon"></i>
                        <p class="yd-empty-state__title">Nenhum resultado para "${escapeHtml(searchTerm)}"</p>
                        <p class="yd-empty-state__desc">Tente outra palavra ou limpe a busca.</p>
                        <button type="button" class="btn btn-sm btn-outline-secondary mt-2" data-clear-target="#searchAlbumTracksInput">
                            <i class="bi bi-x-lg me-1"></i>Limpar busca
                        </button>
                    </div>
                `);
                list.find('[data-clear-target]').on('click', () => {
                    $('#searchAlbumTracksInput').val('').trigger('input');
                });
                return;
            }
            list.html(`
                <div class="yd-empty-state">
                    <i class="bi bi-music-note-list yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Sem faixas</p>
                </div>
            `);
            return;
        }

        const sortMode = albumTrackSortMode();
        tracks.forEach((track, index) => {
            const num = sortMode === 'track' && track.track_number != null
                ? track.track_number
                : index + 1;
            const readyTrack = track.download_status === 'ready';
            const errorTrack = track.download_status === 'error';
            const statusLabel = readyTrack
                ? ''
                : `<span class="badge bg-secondary">${escapeHtml(track.download_status || 'pendente')}</span>`;
            const playing = queueIndex >= 0 && albumQueue[queueIndex] && albumQueue[queueIndex].id === track.id;
            const title = track.title || track.name || '';
            const titleHtml = searchTerm
                ? highlightText(title, searchTerm)
                : escapeHtml(title);
            const artistName = resolveTrackListArtist(track);
            const artistHtml = artistName
                ? (searchTerm ? highlightText(artistName, searchTerm) : escapeHtml(artistName))
                : '<span class="text-secondary">Artista desconhecido</span>';
            const deleteBtnHtml = errorTrack
                ? `<button type="button" class="btn btn-sm btn-outline-danger yd-action-btn album-track-delete" aria-label="Excluir faixa com erro" title="Excluir faixa com erro">
                        <i class="bi bi-trash"></i>
                    </button>`
                : '';
            const row = $(`
                <div class="yd-album-track ${readyTrack ? 'is-ready' : ''} ${playing ? 'is-playing' : ''}" data-id="${escapeHtml(track.id)}">
                    <span class="yd-album-track__num">${escapeHtml(num)}</span>
                    <div class="yd-album-track__meta">
                        <span class="yd-album-track__title" title="${escapeHtml(title)}">${titleHtml}</span>
                        <span class="yd-album-track__artist" title="${escapeHtml(artistName || 'Artista desconhecido')}">${artistHtml}</span>
                        ${mediaCategoryChipsHtml('audio', track.id)}
                    </div>
                    ${playCountBadge('audio', track, 'yd-album-track__plays')}
                    ${statusLabel}
                    <div class="yd-action-group">
                        <button type="button" class="btn btn-sm btn-outline-danger yd-action-btn album-track-play" ${readyTrack ? '' : 'disabled'} title="Tocar">
                            <i class="bi bi-play-fill"></i>
                        </button>
                        ${mediaLibraryButtonsHtml()}
                        ${deleteBtnHtml}
                    </div>
                </div>
            `);
            bindMediaLibraryButtons(row, 'audio', track);
            if (readyTrack) {
                row.on('click', (e) => {
                    if ($(e.target).closest('.album-track-play, .album-track-delete').length) return;
                    playAlbumFromTrack(track.id);
                });
                row.find('.album-track-play').on('click', (e) => {
                    e.stopPropagation();
                    playAlbumFromTrack(track.id);
                });
            }
            if (errorTrack) {
                row.find('.album-track-delete').on('click', (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    confirmDeleteAudio(track);
                });
            }
            list.append(row);
        });
    }

    function shuffleInPlace(list) {
        for (let i = list.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [list[i], list[j]] = [list[j], list[i]];
        }
        return list;
    }

    /**
     * Build play queue from ready tracks.
     * @param {string} [startTrackId] keep this track as the current index
     * @param {{ keepCurrentPlaying?: boolean }} [opts]
     *   keepCurrentPlaying: when enabling shuffle mid-play, put current first
     *   and only shuffle the remaining tracks (Spotify-style).
     */
    /** Faixas da origem atual da fila, na ordem de exibição. */
    function queueSourceTracks() {
        const src = playerQueueSource;
        if (!src) return [];
        if (src.kind === 'album') {
            // Prefere o objeto recarregado do mesmo álbum (artistas/faixas atualizados).
            const album = (currentAlbum && src.album && currentAlbum.id === src.album.id)
                ? currentAlbum
                : src.album;
            return orderedAlbumTracks((album && album.tracks) || []);
        }
        return (src.tracks || []).slice();
    }

    function buildAlbumQueue(startTrackId, opts = {}) {
        const { keepCurrentPlaying = false } = opts;
        const tracks = queueSourceTracks();
        // Na aba Áudio, o item clicado entra mesmo sem status (vindo de Pastas/
        // Transcrições); em Álbuns, só faixas prontas, como antes.
        const pinnedId = playerQueueSource && playerQueueSource.kind === 'audios'
            ? startTrackId
            : null;
        const ready = tracks.filter(t => t.download_status === 'ready' || (pinnedId && t.id === pinnedId));
        if (!ready.length) {
            albumQueue = [];
            queueIndex = -1;
            return false;
        }

        let ordered = ready.slice();

        if (albumShuffle) {
            if (keepCurrentPlaying && startTrackId) {
                const current = ordered.find(t => t.id === startTrackId);
                const rest = ordered.filter(t => t.id !== startTrackId);
                shuffleInPlace(rest);
                ordered = current ? [current, ...rest] : rest;
                albumQueue = ordered;
                queueIndex = current ? 0 : 0;
                return true;
            }
            shuffleInPlace(ordered);
        }

        albumQueue = ordered;
        if (startTrackId) {
            const idx = albumQueue.findIndex(t => t.id === startTrackId);
            queueIndex = idx >= 0 ? idx : 0;
        } else {
            queueIndex = 0;
        }
        return true;
    }

    /** Rebuild queue when shuffle is toggled without restarting the current track. */
    function rebuildAlbumQueueForShuffleToggle() {
        if (!playerQueueSource) return;
        const currentId = (queueIndex >= 0 && albumQueue[queueIndex])
            ? albumQueue[queueIndex].id
            : null;
        if (!currentId) {
            // Nothing playing yet — queue will be built on next Play.
            return;
        }
        buildAlbumQueue(currentId, { keepCurrentPlaying: albumShuffle });
    }

    function useCurrentAlbumAsQueueSource() {
        playerQueueSource = currentAlbum ? { kind: 'album', album: currentAlbum } : null;
    }

    function playAlbumAll() {
        useCurrentAlbumAsQueueSource();
        if (!buildAlbumQueue()) {
            showToast('Nenhuma faixa pronta para tocar', 'warning');
            return;
        }
        playAlbumAtIndex(queueIndex);
    }

    /** Play sem nada carregado: toca a lista da aba Áudio ou o álbum aberto. */
    function playFromVisibleContext() {
        if ($('#audio-pane').hasClass('active')) {
            const first = renderedAudios.find(t => t.download_status === 'ready');
            if (!first) {
                showToast('Nenhum áudio pronto para tocar', 'warning');
                return;
            }
            playAudio(first);
            return;
        }
        playAlbumAll();
    }

    function playAlbumFromTrack(trackId) {
        useCurrentAlbumAsQueueSource();
        if (!buildAlbumQueue(trackId)) {
            showToast('Faixa ainda não está pronta', 'warning');
            return;
        }
        playAlbumAtIndex(queueIndex);
    }

    function audioStreamUrl(track) {
        return `${API_BASE_URL}/audio/stream/${encodeURIComponent(track.id)}?token=${encodeURIComponent(authToken)}`;
    }

    function playAlbumAtIndex(index) {
        if (index < 0 || index >= albumQueue.length) return;
        queueIndex = index;
        const track = albumQueue[queueIndex];
        const audio = document.getElementById('albumAudioPlayer');
        if (!audio || !authToken) {
            showToast('Não autenticado', 'error');
            return;
        }

        audio.src = audioStreamUrl(track);
        audioPlayTracker.start(track.id);
        applyAlbumVolume();
        syncAlbumLoopAttribute();
        audio.load();
        // load() reseta playbackRate para defaultPlaybackRate: reaplicar.
        applyPlayerSpeed();
        const playPromise = audio.play();
        if (playPromise && typeof playPromise.catch === 'function') {
            playPromise.catch(err => {
                console.error('Album play error:', err);
                showToast('Erro ao reproduzir faixa', 'error');
            });
        }

        const artist = resolvePlayingArtist(track);
        const cover = playerQueueSource && playerQueueSource.kind === 'album'
            ? albumCoverUrl(playerQueueSource.album, albumQueue)
            : albumCoverUrl(null, [track]);
        $('#albumPlayerTitle').text(track.title || track.name || 'Faixa');
        $('#albumPlayerArtist').text(artist || 'Artista desconhecido');
        setCoverElement($('#albumPlayerCover'), cover);
        setAlbumPlayIcon(true);
        highlightPlayingTrack(track.id);
        syncPlayerBarVisibility();
    }

    function highlightPlayingTrack(trackId) {
        currentAudioId = trackId || null;
        $('#albumTrackList .yd-album-track').removeClass('is-playing');
        $('#audioList .yd-media-item').removeClass('active');
        if (trackId) {
            $(`#albumTrackList .yd-album-track[data-id="${CSS.escape(String(trackId))}"]`).addClass('is-playing');
            $(`#audioList .yd-media-item[data-id="${CSS.escape(String(trackId))}"]`).addClass('active');
        }
    }

    /** Para o player compartilhado e limpa fila, barra e destaques. */
    function stopPlayer() {
        const audio = document.getElementById('albumAudioPlayer');
        if (audio) {
            audio.pause();
            audio.removeAttribute('src');
            audio.load();
        }
        albumQueue = [];
        queueIndex = -1;
        playerQueueSource = null;
        $('#albumPlayerTitle').text('Nenhuma faixa');
        $('#albumPlayerArtist').text('—');
        setCoverElement($('#albumPlayerCover'), null);
        $('#albumCurrentTime').text(formatAlbumTime(0));
        $('#albumDuration').text(formatAlbumTime(0));
        $('#albumSeekBar').val(0);
        setAlbumPlayIcon(false);
        highlightPlayingTrack(null);
        syncPlayerBarVisibility();
    }

    /** Remove uma faixa excluída da fila; se for a atual, para o player. */
    function removeTrackFromPlayer(trackId) {
        if (!trackId) return;
        const current = queueIndex >= 0 ? albumQueue[queueIndex] : null;
        if (current && current.id === trackId) {
            stopPlayer();
            return;
        }
        const idx = albumQueue.findIndex(t => t.id === trackId);
        if (idx >= 0) {
            albumQueue.splice(idx, 1);
            if (idx < queueIndex) queueIndex -= 1;
        }
        if (playerQueueSource && playerQueueSource.kind === 'audios') {
            playerQueueSource.tracks = playerQueueSource.tracks.filter(t => t.id !== trackId);
        }
    }

    function loadPlayerSpeed() {
        const v = parseFloat(localStorage.getItem('yd-player-speed'));
        playerSpeed = PLAYER_SPEEDS.includes(v) ? v : 1;
        applyPlayerSpeed();
    }

    function applyPlayerSpeed() {
        const audio = document.getElementById('albumAudioPlayer');
        if (audio) {
            audio.defaultPlaybackRate = playerSpeed;
            audio.playbackRate = playerSpeed;
        }
        const select = document.getElementById('albumSpeedSelect');
        if (select && parseFloat(select.value) !== playerSpeed) {
            select.value = String(playerSpeed);
        }
        $('#albumSpeedSelect').toggleClass('is-active', playerSpeed !== 1);
    }

    function setPlayerSpeed(value) {
        const v = parseFloat(value);
        playerSpeed = PLAYER_SPEEDS.includes(v) ? v : 1;
        applyPlayerSpeed();
        try {
            localStorage.setItem('yd-player-speed', String(playerSpeed));
        } catch (e) {
            /* ignore quota / private mode */
        }
    }

    /** A barra só aparece nas abas Áudio e Álbuns; o áudio segue tocando nas demais. */
    /**
     * A barra fica sempre em Áudio e Álbuns; nas outras abas, só enquanto
     * houver faixa carregada, para pausar/trocar sem voltar à aba Áudio.
     */
    function syncPlayerBarVisibility(targetPane) {
        const pane = targetPane || `#${$('#mainTabContent > .tab-pane.active').attr('id') || ''}`;
        const hasTrack = queueIndex >= 0 && !!albumQueue[queueIndex];
        const show = pane === '#audio-pane' || pane === '#albums-pane' || hasTrack;
        $('#albumPlayerBar').prop('hidden', !show);
    }

    function setAlbumPlayIcon(playing) {
        const icon = $('#albumPlayPauseBtn i');
        icon.toggleClass('bi-play-fill', !playing);
        icon.toggleClass('bi-pause-fill', playing);
    }

    function loadAlbumVolume() {
        const raw = localStorage.getItem('yd-album-volume');
        let v = raw != null ? parseFloat(raw) : 1;
        if (!Number.isFinite(v)) v = 1;
        albumVolume = Math.min(1, Math.max(0, v));
        if (albumVolume > 0) {
            albumVolumeBeforeMute = albumVolume;
        }
        applyAlbumVolume();
    }

    function persistAlbumVolume() {
        try {
            localStorage.setItem('yd-album-volume', String(albumVolume));
        } catch (e) {
            /* ignore quota / private mode */
        }
    }

    function updateAlbumVolumeIcon() {
        const icon = $('#albumVolumeIcon');
        if (!icon.length) return;
        icon.removeClass('bi-volume-mute-fill bi-volume-off-fill bi-volume-down-fill bi-volume-up-fill');
        if (albumVolume <= 0) {
            icon.addClass('bi-volume-mute-fill');
        } else if (albumVolume < 0.35) {
            icon.addClass('bi-volume-down-fill');
        } else {
            icon.addClass('bi-volume-up-fill');
        }
        $('#albumMuteBtn').toggleClass('is-active', albumVolume <= 0);
        $('#albumMuteBtn').attr('title', albumVolume <= 0 ? 'Ativar som' : 'Mudo');
    }

    function applyAlbumVolume() {
        const audio = document.getElementById('albumAudioPlayer');
        if (audio) {
            audio.volume = albumVolume;
            audio.muted = albumVolume <= 0;
        }
        const bar = document.getElementById('albumVolumeBar');
        if (bar && Math.abs(parseFloat(bar.value) - albumVolume) > 0.001) {
            bar.value = String(albumVolume);
        }
        updateAlbumVolumeIcon();
    }

    function setAlbumVolume(value, { persist = true } = {}) {
        let v = parseFloat(value);
        if (!Number.isFinite(v)) v = 1;
        albumVolume = Math.min(1, Math.max(0, v));
        if (albumVolume > 0) {
            albumVolumeBeforeMute = albumVolume;
        }
        applyAlbumVolume();
        if (persist) persistAlbumVolume();
    }

    function toggleAlbumMute() {
        if (albumVolume > 0) {
            albumVolumeBeforeMute = albumVolume;
            setAlbumVolume(0);
        } else {
            setAlbumVolume(albumVolumeBeforeMute > 0 ? albumVolumeBeforeMute : 1);
        }
    }

    function toggleAlbumPlayPause() {
        const audio = document.getElementById('albumAudioPlayer');
        if (!audio) return;
        if (!audio.getAttribute('src') || queueIndex < 0) {
            playFromVisibleContext();
            return;
        }
        if (audio.paused) {
            audio.play().catch(() => showToast('Erro ao reproduzir faixa', 'error'));
        } else {
            audio.pause();
        }
    }

    function playAlbumNext() {
        if (!albumQueue.length) {
            if (!playerQueueSource) useCurrentAlbumAsQueueSource();
            if (playerQueueSource) buildAlbumQueue();
            if (!albumQueue.length) return;
        }
        if (queueIndex < albumQueue.length - 1) {
            playAlbumAtIndex(queueIndex + 1);
            return;
        }
        if (albumRepeatMode === 'all') {
            if (albumShuffle && albumQueue.length > 1) {
                const lastId = albumQueue[queueIndex] && albumQueue[queueIndex].id;
                buildAlbumQueue();
                if (albumQueue.length > 1 && albumQueue[0].id === lastId) {
                    const j = 1 + Math.floor(Math.random() * (albumQueue.length - 1));
                    [albumQueue[0], albumQueue[j]] = [albumQueue[j], albumQueue[0]];
                }
            }
            playAlbumAtIndex(0);
        }
    }

    function playAlbumPrev() {
        const audio = document.getElementById('albumAudioPlayer');
        if (audio && audio.currentTime > 3) {
            audio.currentTime = 0;
            return;
        }
        if (!albumQueue.length) return;
        if (queueIndex > 0) {
            playAlbumAtIndex(queueIndex - 1);
        } else if (albumRepeatMode === 'all') {
            playAlbumAtIndex(albumQueue.length - 1);
        } else if (audio) {
            audio.currentTime = 0;
        }
    }

    function cycleAlbumRepeat() {
        const modes = ['off', 'all', 'one'];
        const idx = modes.indexOf(albumRepeatMode);
        const next = modes[(idx >= 0 ? idx + 1 : 1) % modes.length];
        albumRepeatMode = next;
        const btn = $('#albumRepeatBtn');
        btn.attr('data-mode', next);
        btn.toggleClass('is-active', next !== 'off');
        const icon = btn.find('i');
        icon.removeClass('bi-repeat bi-repeat-1');
        icon.addClass(next === 'one' ? 'bi-repeat-1' : 'bi-repeat');
        const titles = {
            off: 'Repetir: desligado',
            all: 'Repetir: álbum',
            one: 'Repetir: faixa',
        };
        btn.attr('title', titles[next] || 'Repetir');
        syncAlbumLoopAttribute();
    }

    function onAlbumTimeUpdate() {
        const audio = document.getElementById('albumAudioPlayer');
        if (!audio) return;
        audioPlayTracker.tick(audio);
        if (albumSeeking) return;
        const cur = audio.currentTime || 0;
        const dur = audio.duration || 0;
        $('#albumCurrentTime').text(formatAlbumTime(cur));
        $('#albumDuration').text(formatAlbumTime(dur));
        if (dur > 0) {
            $('#albumSeekBar').val((cur / dur) * 100);
        }
    }

    function syncAlbumLoopAttribute() {
        const audio = document.getElementById('albumAudioPlayer');
        if (audio) {
            // Native loop is more reliable than reloading the same src on ended.
            audio.loop = albumRepeatMode === 'one';
        }
    }

    function onAlbumEnded() {
        // With loop=true (repeat one), browsers usually do not fire ended.
        // Keep this branch as a fallback if loop is unsupported.
        if (albumRepeatMode === 'one') {
            const audio = document.getElementById('albumAudioPlayer');
            if (audio) {
                audio.currentTime = 0;
                const p = audio.play();
                if (p && typeof p.catch === 'function') {
                    p.catch(() => showToast('Erro ao repetir faixa', 'error'));
                }
                setAlbumPlayIcon(true);
            }
            return;
        }
        if (queueIndex < albumQueue.length - 1) {
            playAlbumAtIndex(queueIndex + 1);
            return;
        }
        // Last track
        if (albumRepeatMode === 'all') {
            if (albumShuffle && albumQueue.length > 1) {
                // New random order for the next cycle; keep continuity by
                // not forcing the same first track as the last one when possible.
                const lastId = albumQueue[queueIndex] && albumQueue[queueIndex].id;
                buildAlbumQueue();
                if (albumQueue.length > 1 && albumQueue[0].id === lastId) {
                    // Swap first with another random track
                    const j = 1 + Math.floor(Math.random() * (albumQueue.length - 1));
                    [albumQueue[0], albumQueue[j]] = [albumQueue[j], albumQueue[0]];
                }
                playAlbumAtIndex(0);
            } else {
                playAlbumAtIndex(0);
            }
            return;
        }
        setAlbumPlayIcon(false);
    }

    // ========================================
    // Folder Functions
    // ========================================
    async function loadFolders(parentId = null) {
        if (!authToken) {
            await authenticate();
            return;
        }

        try {
            let url = `${API_BASE_URL}/folders`;
            if (parentId) {
                url = `${API_BASE_URL}/folders/${parentId}/children`;
            } else {
                url = `${API_BASE_URL}/folders/root`;
            }

            const response = await $.ajax({
                url: url,
                method: 'GET',
                headers: getAuthHeaders()
            });

            currentFolders = response || [];
            currentFolderId = parentId;
            renderFolderList(currentFolders);

            // Update back button state
            $('#backToParentBtn').prop('disabled', !parentId);

            // Load folder items
            if (parentId) {
                loadFolderItems(parentId);
            } else {
                renderFolderItems([], []);
            }

            // Load unorganized items
            loadUnorganizedItems();

        } catch (error) {
            console.error('Error loading folders:', error);
            if (error.status === 401) {
                authenticate();
            } else {
                renderFolderList([]);
            }
        }
    }

    function renderFolderList(folders) {
        const container = $('#folderList');
        container.empty();

        if (folders.length === 0) {
            container.html(`
                <div class="yd-empty-state">
                    <i class="bi bi-folder2 yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Nenhuma pasta encontrada</p>
                    <p class="yd-empty-state__desc">Clique em "Nova Pasta" para criar</p>
                </div>
            `);
            return;
        }

        folders.forEach(folder => {
            const iconClass = folderIconClass(folder.icon);
            const colorStyle = `color: ${folderIconColor(folder.color)}`;
            // kind=album always; legacy playlist folders may still lack kind until restart backfill
            const isAlbum = folder.kind === 'album' ||
                (folder.kind !== 'playlist' && (folder.icon === 'playlist' || folder.description === 'Playlist'));
            const playAlbumBtn = isAlbum
                ? `<button class="btn btn-sm btn-outline-danger yd-action-btn play-album-btn" data-id="${escapeHtml(folder.id)}" title="Tocar álbum">
                       <i class="bi bi-play-fill"></i>
                   </button>`
                : '';

            const item = $(`
                <a href="#" class="yd-folder-item" data-id="${escapeHtml(folder.id)}">
                    <div class="d-flex w-100 align-items-center">
                        <div class="me-3">
                            <i class="bi bi-${iconClass} yd-folder-icon" style="${colorStyle}"></i>
                        </div>
                        <div class="flex-grow-1 min-width-0">
                            <h6 class="yd-media-title text-truncate">${escapeHtml(folder.name)}</h6>
                            ${folder.description ? `<small class="yd-media-meta">${escapeHtml(folder.description)}</small>` : ''}
                            ${folderCategorySummaryHtml(folder.id, 4)}
                        </div>
                        <div class="ms-2 yd-action-group">
                            ${playAlbumBtn}
                            <button class="btn btn-sm btn-outline-secondary yd-action-btn edit-folder-btn" data-id="${escapeHtml(folder.id)}" title="Editar">
                                <i class="bi bi-pencil"></i>
                            </button>
                            <button class="btn btn-sm btn-outline-danger yd-action-btn delete-folder-btn" data-id="${escapeHtml(folder.id)}" title="Excluir">
                                <i class="bi bi-trash"></i>
                            </button>
                        </div>
                    </div>
                </a>
            `);

            // Navigate into folder
            item.on('click', (e) => {
                if ($(e.target).closest('.edit-folder-btn, .delete-folder-btn, .play-album-btn').length === 0) {
                    e.preventDefault();
                    navigateToFolder(folder);
                }
            });

            item.find('.play-album-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                openAlbumById(folder.id, { autoplay: true });
            });

            // Edit folder
            item.find('.edit-folder-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                openEditFolderModal(folder);
            });

            // Delete folder
            item.find('.delete-folder-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                confirmDeleteFolder(folder);
            });

            container.append(item);
        });
    }

    async function navigateToFolder(folder) {
        folderPath.push(folder);
        updateBreadcrumb();
        await loadFolders(folder.id);
        await loadFolderItems(folder.id);
    }

    async function navigateToRoot() {
        folderPath = [];
        currentFolderId = null;
        updateBreadcrumb();
        await loadFolders(null);
    }

    async function navigateBack() {
        if (folderPath.length > 0) {
            folderPath.pop();
            const parentFolder = folderPath.length > 0 ? folderPath[folderPath.length - 1] : null;
            currentFolderId = parentFolder ? parentFolder.id : null;
            updateBreadcrumb();
            await loadFolders(currentFolderId);
        }
    }

    function updateBreadcrumb() {
        const container = $('#folderBreadcrumb');
        container.empty();

        // Root
        const rootItem = $(`
            <li class="breadcrumb-item ${folderPath.length === 0 ? 'active' : ''}">
                <a href="#" class="text-decoration-none breadcrumb-link">
                    <i class="bi bi-house-fill me-1"></i>Raiz
                </a>
            </li>
        `);
        if (folderPath.length > 0) {
            rootItem.find('a').on('click', (e) => {
                e.preventDefault();
                navigateToRoot();
            });
        }
        container.append(rootItem);

        // Folder path
        folderPath.forEach((folder, index) => {
            const isLast = index === folderPath.length - 1;
            const pathItem = $(`
                <li class="breadcrumb-item ${isLast ? 'active' : ''}">
                    ${isLast ? escapeHtml(folder.name) : `<a href="#" class="text-decoration-none breadcrumb-link">${escapeHtml(folder.name)}</a>`}
                </li>
            `);
            if (!isLast) {
                pathItem.find('a').on('click', (e) => {
                    e.preventDefault();
                    // Navigate to this folder
                    folderPath = folderPath.slice(0, index + 1);
                    currentFolderId = folder.id;
                    updateBreadcrumb();
                    loadFolders(folder.id);
                });
            }
            container.append(pathItem);
        });
    }

    async function loadFolderItems(folderId) {
        if (!authToken) return;

        const selected = folderPath[folderPath.length - 1];
        const isCollection = selected && selected.id === folderId && selected.kind === 'playlist';

        if (isCollection) {
            const container = $('#folderItemList');
            container.html(`
                <div class="yd-empty-state">
                    <div class="spinner-border text-danger mb-3" role="status">
                        <span class="visually-hidden">Carregando...</span>
                    </div>
                    <p class="mb-0">Carregando coleção...</p>
                </div>
            `);
            try {
                const folder = await $.ajax({
                    url: `${API_BASE_URL}/folders/${folderId}`,
                    method: 'GET',
                    headers: getAuthHeaders(),
                });
                currentCollection = {
                    folder,
                    videos: folder.videos || [],
                };
                renderCollectionChrome(container, currentCollection, { context: 'folders' });
                $('#folderItemCount').text(videoCountLabel(currentCollection.videos.length));
            } catch (error) {
                console.error('Error loading folder collection:', error);
                renderCollectionChrome($('#folderItemList'), { folder: selected, videos: [] }, {
                    context: 'folders',
                    error: true,
                    onRetry: () => loadFolderItems(folderId),
                });
            }
            return;
        }

        try {
            const response = await $.ajax({
                url: `${API_BASE_URL}/folders/${folderId}/items`,
                method: 'GET',
                headers: getAuthHeaders()
            });

            renderFolderItems(response.audios || [], response.videos || []);
            $('#folderItemCount').text(`${response.item_count || 0} itens`);

        } catch (error) {
            console.error('Error loading folder items:', error);
            renderFolderItems([], []);
        }
    }

    function renderFolderItems(audios, videos) {
        const container = $('#folderItemList');
        container.empty();

        const allItems = [
            ...audios.map(a => ({ ...a, itemType: 'audio' })),
            ...videos.map(v => ({ ...v, itemType: 'video' }))
        ];

        if (allItems.length === 0) {
            container.html(`
                <div class="yd-empty-state">
                    <i class="bi bi-inbox yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Pasta vazia</p>
                    <p class="yd-empty-state__desc">Mova itens para esta pasta</p>
                </div>
            `);
            return;
        }

        allItems.forEach(item => {
            const isAudio = item.itemType === 'audio';
            const icon = isAudio ? 'bi-music-note-beamed' : 'bi-camera-video';
            const thumbClass = isAudio ? 'yd-media-thumb--audio' : 'yd-media-thumb--video';
            const typeBadge = isAudio ?
                '<span class="yd-badge yd-badge--audio">Áudio</span>' :
                '<span class="yd-badge yd-badge--video">Vídeo</span>';
            const isSelected = selectedItems.some(s => s.id === item.id && s.type === item.itemType);

            const element = $(`
                <div class="yd-media-item folder-media-item ${isSelected ? 'selected' : ''}" data-id="${escapeHtml(item.id)}" data-type="${item.itemType}">
                    <div class="d-flex w-100 align-items-center">
                        <div class="form-check me-2">
                            <input class="form-check-input item-checkbox" type="checkbox" ${isSelected ? 'checked' : ''}
                                   data-id="${escapeHtml(item.id)}" data-type="${item.itemType}">
                        </div>
                        <div class="me-3">
                            <div class="yd-media-thumb ${thumbClass}">
                                <i class="bi ${icon}"></i>
                            </div>
                        </div>
                        <div class="flex-grow-1 min-width-0">
                            <h6 class="yd-media-title text-truncate">${escapeHtml(item.title || item.name)}</h6>
                            <div class="yd-media-meta">
                                ${typeBadge}
                                <span class="ms-2"><i class="bi bi-hdd me-1"></i>${formatFileSize(item.filesize)}</span>
                            </div>
                        </div>
                        <div class="ms-2 yd-action-group">
                            <button class="btn btn-sm btn-success yd-action-btn play-item-btn" data-id="${escapeHtml(item.id)}" data-type="${item.itemType}" title="Reproduzir">
                                <i class="bi bi-play-fill"></i>
                            </button>
                            ${item.transcription_status === 'ended' ? `
                            <button class="btn btn-sm btn-outline-info yd-action-btn view-transcription-btn" data-id="${escapeHtml(item.id)}" data-type="${item.itemType}" title="Ver Transcrição">
                                <i class="bi bi-eye"></i>
                            </button>` : ''}
                            <button class="btn btn-sm btn-outline-secondary yd-action-btn move-item-btn" data-id="${escapeHtml(item.id)}" data-type="${item.itemType}" title="Mover">
                                <i class="bi bi-arrow-right-circle"></i>
                            </button>
                            <button class="btn btn-sm btn-outline-warning yd-action-btn remove-from-folder-btn" data-id="${escapeHtml(item.id)}" data-type="${item.itemType}" title="Remover da pasta">
                                <i class="bi bi-x-circle"></i>
                            </button>
                        </div>
                    </div>
                </div>
            `);

            element.find('.item-checkbox').on('change', (e) => {
                e.stopPropagation();
                toggleItemSelection(item.id, item.itemType, e.target.checked);
                element.toggleClass('selected', e.target.checked);
            });

            element.find('.play-item-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                playItemFromFolder(item, item.itemType);
            });

            element.find('.view-transcription-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                viewTranscription(item.id, item.title || item.name, item.name, item.itemType);
            });

            element.find('.move-item-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                openMoveItemModal(item, item.itemType);
            });

            element.find('.remove-from-folder-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                removeItemFromFolder(item.id, item.itemType);
            });

            container.append(element);
        });
    }

    async function loadUnorganizedItems() {
        if (!authToken) return;

        try {
            const [audioResponse, videoResponse] = await Promise.all([
                $.ajax({
                    url: `${API_BASE_URL}/audio/list`,
                    method: 'GET',
                    headers: getAuthHeaders()
                }),
                $.ajax({
                    url: `${API_BASE_URL}/video/list-downloads`,
                    method: 'GET',
                    headers: getAuthHeaders()
                })
            ]);

            const unorganizedAudios = (audioResponse.audio_files || []).filter(a => !a.folder_id);
            const unorganizedVideos = (videoResponse.videos || []).filter(v => !v.folder_id);

            renderUnorganizedItems(unorganizedAudios, unorganizedVideos);
            $('#unorganizedItemCount').text(`${unorganizedAudios.length + unorganizedVideos.length} itens`);

        } catch (error) {
            console.error('Error loading unorganized items:', error);
        }
    }

    function renderUnorganizedItems(audios, videos) {
        const container = $('#unorganizedItemList');
        container.empty();

        const allItems = [
            ...audios.map(a => ({ ...a, itemType: 'audio' })),
            ...videos.map(v => ({ ...v, itemType: 'video' }))
        ];

        if (allItems.length === 0) {
            container.html(`
                <div class="yd-empty-state">
                    <i class="bi bi-check-circle yd-empty-state__icon"></i>
                    <p class="yd-empty-state__desc">Todos os itens estão organizados em pastas</p>
                </div>
            `);
            return;
        }

        allItems.forEach(item => {
            const isAudio = item.itemType === 'audio';
            const icon = isAudio ? 'bi-music-note-beamed' : 'bi-camera-video';
            const thumbClass = isAudio ? 'yd-media-thumb--audio' : 'yd-media-thumb--video';
            const typeBadge = isAudio ?
                '<span class="yd-badge yd-badge--audio">Áudio</span>' :
                '<span class="yd-badge yd-badge--video">Vídeo</span>';
            const isSelected = selectedItems.some(s => s.id === item.id && s.type === item.itemType);

            const element = $(`
                <div class="yd-media-item unorganized-item ${isSelected ? 'selected' : ''}" data-id="${escapeHtml(item.id)}" data-type="${item.itemType}">
                    <div class="d-flex w-100 align-items-center">
                        <div class="form-check me-2">
                            <input class="form-check-input item-checkbox" type="checkbox" ${isSelected ? 'checked' : ''}
                                   data-id="${escapeHtml(item.id)}" data-type="${item.itemType}">
                        </div>
                        <div class="me-3">
                            <div class="yd-media-thumb ${thumbClass}">
                                <i class="bi ${icon}"></i>
                            </div>
                        </div>
                        <div class="flex-grow-1 min-width-0">
                            <h6 class="yd-media-title text-truncate">${escapeHtml(item.title || item.name)}</h6>
                            <div class="yd-media-meta">
                                ${typeBadge}
                                <span class="ms-2"><i class="bi bi-hdd me-1"></i>${formatFileSize(item.filesize)}</span>
                            </div>
                        </div>
                        <div class="ms-2 yd-action-group">
                            <button class="btn btn-sm btn-success yd-action-btn play-item-btn" data-id="${escapeHtml(item.id)}" data-type="${item.itemType}" title="Reproduzir">
                                <i class="bi bi-play-fill"></i>
                            </button>
                            ${item.transcription_status === 'ended' ? `
                            <button class="btn btn-sm btn-outline-info yd-action-btn view-transcription-btn" data-id="${escapeHtml(item.id)}" data-type="${item.itemType}" title="Ver Transcrição">
                                <i class="bi bi-eye"></i>
                            </button>` : ''}
                            <button class="btn btn-sm btn-danger yd-action-btn move-to-folder-btn" data-id="${escapeHtml(item.id)}" data-type="${item.itemType}" title="Mover para pasta">
                                <i class="bi bi-folder-plus"></i>
                            </button>
                        </div>
                    </div>
                </div>
            `);

            element.find('.item-checkbox').on('change', (e) => {
                e.stopPropagation();
                toggleItemSelection(item.id, item.itemType, e.target.checked);
                element.toggleClass('selected', e.target.checked);
            });

            element.find('.play-item-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                playItemFromFolder(item, item.itemType);
            });

            element.find('.view-transcription-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                viewTranscription(item.id, item.title || item.name, item.name, item.itemType);
            });

            element.find('.move-to-folder-btn').on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                openMoveItemModal(item, item.itemType);
            });

            container.append(element);
        });
    }

    // Folder CRUD operations
    function openCreateFolderModal() {
        $('#folderEditId').val('');
        $('#folderName').val('');
        $('#folderDescription').val('');
        $('#folderColor').val('#FFC107');
        $('#folderIcon').val('folder2');
        $('#folderModalLabel').html('<i class="bi bi-folder-plus text-warning me-2"></i>Nova Pasta');
        folderModal.show();
    }

    function openEditFolderModal(folder) {
        $('#folderEditId').val(folder.id);
        $('#folderName').val(folder.name);
        $('#folderDescription').val(folder.description || '');
        $('#folderColor').val(folder.color || '#FFC107');
        $('#folderIcon').val(folder.icon || 'folder2');
        $('#folderModalLabel').html('<i class="bi bi-pencil text-warning me-2"></i>Editar Pasta');
        folderModal.show();
    }

    async function saveFolder() {
        const folderId = $('#folderEditId').val();
        const name = $('#folderName').val().trim();
        const description = $('#folderDescription').val().trim();
        const color = $('#folderColor').val();
        const icon = $('#folderIcon').val();

        if (!name) {
            showToast('Nome da pasta é obrigatório', 'warning');
            return;
        }

        try {
            showLoading(folderId ? 'Atualizando pasta...' : 'Criando pasta...');

            const data = {
                name: name,
                description: description || null,
                color: color,
                icon: icon,
                parent_id: currentFolderId
            };

            if (folderId) {
                // Update
                await $.ajax({
                    url: `${API_BASE_URL}/folders/${folderId}`,
                    method: 'PUT',
                    headers: getAuthHeaders(),
                    data: JSON.stringify(data)
                });
                showToast('Pasta atualizada com sucesso!', 'success');
            } else {
                // Create
                await $.ajax({
                    url: `${API_BASE_URL}/folders`,
                    method: 'POST',
                    headers: getAuthHeaders(),
                    data: JSON.stringify(data)
                });
                showToast('Pasta criada com sucesso!', 'success');
            }

            hideLoading();
            folderModal.hide();
            loadFolders(currentFolderId);

        } catch (error) {
            hideLoading();
            console.error('Error saving folder:', error);
            const message = error.responseJSON?.detail || 'Erro ao salvar pasta';
            showToast(message, 'error');
        }
    }

    let pendingDeleteFolder = null;

    function confirmDeleteFolder(folder) {
        pendingDeleteFolder = folder;
        pendingDeleteItem = null;
        pendingDeleteType = 'folder';
        $('#deleteItemTitle').text(`Pasta "${folder.name}"`);
        $('#deleteModalLabel').html('<i class="bi bi-exclamation-triangle-fill text-warning me-2"></i>Excluir Pasta');
        deleteModal.show();
    }

    async function deleteFolder(folderId) {
        if (!authToken) {
            showToast('Não autenticado', 'error');
            return;
        }

        try {
            showLoading('Excluindo pasta...');

            await $.ajax({
                url: `${API_BASE_URL}/folders/${folderId}`,
                method: 'DELETE',
                headers: getAuthHeaders()
            });

            hideLoading();
            showToast('Pasta excluída com sucesso!', 'success');
            loadFolders(currentFolderId);

        } catch (error) {
            hideLoading();
            console.error('Error deleting folder:', error);
            const message = error.responseJSON?.detail || 'Erro ao excluir pasta';
            showToast(message, 'error');
        }
    }

    // Move item functions
    async function openMoveItemModal(item, itemType) {
        // Reset to single item mode
        $('#moveBatchMode').val('false');
        $('#moveItemId').val(item.id);
        $('#moveItemType').val(itemType);
        $('#moveModalTitle').text('Mover Item');
        $('#moveItemTitle').text(item.title || item.name);
        $('#moveItemDescription').html(`Mover "<span id="moveItemTitle" class="fw-bold">${escapeHtml(item.title || item.name)}</span>" para:`);

        try {
            // Load all folders with hierarchy
            const container = $('#moveFolderList');
            container.empty();

            // Add root option
            const rootItem = $(`
                <a href="#" class="list-group-item list-group-item-action move-folder-option ${!item.folder_id ? 'active' : ''}" data-folder-id="">
                    <i class="bi bi-house me-2"></i>Raiz (sem pasta)
                </a>
            `);
            rootItem.on('click', (e) => {
                e.preventDefault();
                moveItemToFolder(null);
            });
            container.append(rootItem);

            // Load root folders and recursively load children
            await loadFoldersHierarchy(container, null, 0, item.folder_id);

            moveItemModal.show();

        } catch (error) {
            console.error('Error loading folders for move:', error);
            showToast('Erro ao carregar pastas', 'error');
        }
    }

    async function loadFoldersHierarchy(container, parentId, level, currentFolderIdOfItem) {
        try {
            const url = parentId
                ? `${API_BASE_URL}/folders/${parentId}/children`
                : `${API_BASE_URL}/folders/root`;

            const folders = await $.ajax({
                url: url,
                method: 'GET',
                headers: getAuthHeaders()
            });

            for (const folder of (folders || [])) {
                const iconClass = folderIconClass(folder.icon);
                const isCurrentFolder = folder.id === currentFolderIdOfItem;
                const indent = level * 20; // 20px per level

                const item = $(`
                    <a href="#" class="list-group-item list-group-item-action move-folder-option ${isCurrentFolder ? 'active' : ''}"
                       data-folder-id="${escapeHtml(folder.id)}" style="padding-left: ${16 + indent}px;">
                        <i class="bi bi-${iconClass} me-2" style="color: ${folderIconColor(folder.color)}"></i>
                        ${escapeHtml(folder.name)}
                        ${isCurrentFolder ? '<span class="yd-badge yd-badge--pending ms-2">Atual</span>' : ''}
                    </a>
                `);
                item.on('click', (e) => {
                    e.preventDefault();
                    if (!isCurrentFolder) {
                        moveItemToFolder(folder.id);
                    }
                });
                container.append(item);

                // Recursively load children
                await loadFoldersHierarchy(container, folder.id, level + 1, currentFolderIdOfItem);
            }
        } catch (error) {
            console.error(`Error loading folders for parent ${parentId}:`, error);
        }
    }

    async function moveItemToFolder(folderId) {
        const batchMode = $('#moveBatchMode').val() === 'true';

        if (batchMode) {
            // Batch move mode
            await moveSelectedItemsToFolder(folderId);
        } else {
            // Single item mode
            const itemId = $('#moveItemId').val();
            const itemType = $('#moveItemType').val();

            if (!itemId || !itemType) return;

            try {
                showLoading('Movendo item...');

                const endpoint = itemType === 'audio'
                    ? `${API_BASE_URL}/audio/${itemId}/folder`
                    : `${API_BASE_URL}/video/${itemId}/folder`;

                await $.ajax({
                    url: endpoint,
                    method: 'PUT',
                    headers: getAuthHeaders(),
                    data: JSON.stringify({ folder_id: folderId })
                });

                hideLoading();
                moveItemModal.hide();
                showToast('Item movido com sucesso!', 'success');
                loadCategoryData();  // contagens e resumos por pasta mudam

                // Reload folder contents
                if (currentFolderId) {
                    loadFolderItems(currentFolderId);
                }
                loadUnorganizedItems();

            } catch (error) {
                hideLoading();
                console.error('Error moving item:', error);
                const message = error.responseJSON?.detail || 'Erro ao mover item';
                showToast(message, 'error');
            }
        }
    }

    // Selection management functions
    function toggleItemSelection(itemId, itemType, isSelected) {
        if (isSelected) {
            // Add to selection if not already present
            if (!selectedItems.some(s => s.id === itemId && s.type === itemType)) {
                selectedItems.push({ id: itemId, type: itemType });
            }
        } else {
            // Remove from selection
            selectedItems = selectedItems.filter(s => !(s.id === itemId && s.type === itemType));
        }
        updateSelectionUI();
    }

    function updateSelectionUI() {
        const count = selectedItems.length;
        $('#selectedCount').text(count);

        if (count > 0) {
            $('#moveSelectedBtn').removeClass('d-none');
            $('#clearSelectionBtn').removeClass('d-none');
        } else {
            $('#moveSelectedBtn').addClass('d-none');
            $('#clearSelectionBtn').addClass('d-none');
        }
    }

    function clearSelection() {
        selectedItems = [];
        updateSelectionUI();
        // Uncheck all checkboxes
        $('.item-checkbox').prop('checked', false);
        $('.folder-media-item, .unorganized-item').removeClass('selected');
    }

    async function openBatchMoveModal() {
        if (selectedItems.length === 0) {
            showToast('Nenhum item selecionado', 'warning');
            return;
        }

        $('#moveBatchMode').val('true');
        $('#moveItemId').val('');
        $('#moveItemType').val('');
        $('#moveModalTitle').text(`Mover ${selectedItems.length} Itens`);
        $('#moveItemDescription').html(`Mover <span class="fw-bold">${selectedItems.length} itens selecionados</span> para:`);

        try {
            const container = $('#moveFolderList');
            container.empty();

            // Add root option
            const rootItem = $(`
                <a href="#" class="list-group-item list-group-item-action move-folder-option" data-folder-id="">
                    <i class="bi bi-house me-2"></i>Raiz (sem pasta)
                </a>
            `);
            rootItem.on('click', (e) => {
                e.preventDefault();
                moveItemToFolder(null);
            });
            container.append(rootItem);

            // Load root folders and recursively load children
            await loadFoldersHierarchy(container, null, 0, null);

            moveItemModal.show();

        } catch (error) {
            console.error('Error loading folders for batch move:', error);
            showToast('Erro ao carregar pastas', 'error');
        }
    }

    async function moveSelectedItemsToFolder(folderId) {
        if (selectedItems.length === 0) return;

        try {
            showLoading(`Movendo ${selectedItems.length} itens...`);

            let successCount = 0;
            let errorCount = 0;

            for (const item of selectedItems) {
                try {
                    const endpoint = item.type === 'audio'
                        ? `${API_BASE_URL}/audio/${item.id}/folder`
                        : `${API_BASE_URL}/video/${item.id}/folder`;

                    await $.ajax({
                        url: endpoint,
                        method: 'PUT',
                        headers: getAuthHeaders(),
                        data: JSON.stringify({ folder_id: folderId })
                    });
                    successCount++;
                } catch (e) {
                    console.error(`Error moving item ${item.id}:`, e);
                    errorCount++;
                }
            }

            hideLoading();
            moveItemModal.hide();

            if (errorCount === 0) {
                showToast(`${successCount} itens movidos com sucesso!`, 'success');
                loadCategoryData();  // contagens e resumos por pasta mudam
            } else {
                showToast(`${successCount} movidos, ${errorCount} falharam`, 'warning');
                loadCategoryData();  // contagens e resumos por pasta mudam
            }

            // Clear selection and reload
            clearSelection();
            if (currentFolderId) {
                loadFolderItems(currentFolderId);
            }
            loadUnorganizedItems();

        } catch (error) {
            hideLoading();
            console.error('Error in batch move:', error);
            showToast('Erro ao mover itens', 'error');
        }
    }

    async function removeItemFromFolder(itemId, itemType) {
        try {
            showLoading('Removendo da pasta...');

            const endpoint = itemType === 'audio'
                ? `${API_BASE_URL}/audio/${itemId}/folder`
                : `${API_BASE_URL}/video/${itemId}/folder`;

            await $.ajax({
                url: endpoint,
                method: 'PUT',
                headers: getAuthHeaders(),
                data: JSON.stringify({ folder_id: null })
            });

            hideLoading();
            showToast('Item removido da pasta!', 'success');
            loadCategoryData();  // contagens e resumos por pasta mudam

            // Reload folder contents
            if (currentFolderId) {
                loadFolderItems(currentFolderId);
            }
            loadUnorganizedItems();

        } catch (error) {
            hideLoading();
            console.error('Error removing item from folder:', error);
            const message = error.responseJSON?.detail || 'Erro ao remover item da pasta';
            showToast(message, 'error');
        }
    }

    // Play item from folder view - switches to appropriate tab and plays
    function playItemFromFolder(item, itemType) {
        if (itemType === 'audio') {
            // Switch to audio tab
            const audioTab = document.getElementById('audio-tab');
            const tab = new bootstrap.Tab(audioTab);
            tab.show();
            // Play audio after tab switch
            setTimeout(() => {
                playAudio(item);
            }, 100);
        } else {
            // Switch to video tab
            const videoTab = document.getElementById('video-tab');
            const tab = new bootstrap.Tab(videoTab);
            tab.show();
            // Play video after tab switch
            setTimeout(() => {
                playVideo(item);
            }, 100);
        }
    }

    // ========================================
    // Helper Functions
    // ========================================
    function getStatusBadge(status, id) {
        if (status === 'downloading' && id) {
            const dl = activeDownloads.get(id);
            const progress = dl ? dl.progress : 0;
            const dlStatus = dl ? dl.status : 'downloading';
            return `<span class="yd-status-badge" data-badge-id="${escapeHtml(id)}">${buildRingProgress(progress, dlStatus)}</span>`;
        }
        const badges = {
            'ready': '<span class="yd-badge yd-badge--ready"><i class="bi bi-check-circle me-1"></i>Pronto</span>',
            'downloading': '<span class="yd-badge yd-badge--downloading"><i class="bi bi-arrow-down-circle me-1"></i>Baixando</span>',
            'pending': '<span class="yd-badge yd-badge--pending"><i class="bi bi-clock me-1"></i>Pendente</span>',
            'error': '<span class="yd-badge yd-badge--error"><i class="bi bi-x-circle me-1"></i>Erro</span>'
        };
        return badges[status] || '';
    }

    function escapeRegex(str) {
        return String(str).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    }

    // Recebe texto CRU e devolve HTML já escapado, com o termo em <mark>. A busca
    // é feita antes do escape, para "amp" ou "<" não casarem com entidades.
    function highlightText(text, searchTerm) {
        if (!searchTerm) return escapeHtml(text);
        return String(text ?? '').split(new RegExp(`(${escapeRegex(searchTerm)})`, 'gi'))
            .map((part, i) => (i % 2 ? `<mark>${escapeHtml(part)}</mark>` : escapeHtml(part)))
            .join('');
    }

    // O trecho da busca vem escapado do servidor, com <mark>. Qualquer outra tag
    // vira texto; as entidades ficam como estão.
    function safeSnippetHtml(snippet) {
        return String(snippet ?? '').split(/(<\/?mark>)/)
            .map((part, i) => (i % 2 ? part : part.replace(/</g, '&lt;').replace(/>/g, '&gt;')))
            .join('');
    }

    // Campos pesquisados em filterList para Áudios/Vídeos. Inclui keywords
    // (array de strings, vindo do to_dict() do modelo) e url (não source_url —
    // o payload usa "url"). title/name continuam sendo os primários.
    const SEARCH_FIELDS = ['title', 'name', 'url'];

    function filterList(items, searchTerm, renderFn) {
        if (!searchTerm) {
            renderFn(items);
            return;
        }

        const term = searchTerm.toLowerCase();
        const filtered = items.filter(item => {
            for (const field of SEARCH_FIELDS) {
                const value = item[field];
                if (typeof value === 'string' && value.toLowerCase().includes(term)) {
                    return true;
                }
            }
            // keywords pode ser array
            const kw = item.keywords;
            if (Array.isArray(kw) && kw.some(k => typeof k === 'string' && k.toLowerCase().includes(term))) {
                return true;
            }
            if (typeof kw === 'string' && kw.toLowerCase().includes(term)) {
                return true;
            }
            return false;
        });

        renderFn(filtered, searchTerm);
    }

    // ========================================
    // Categorias e Trilhas de estudo
    // ========================================
    // Categorias marcam áudios/vídeos (muitos-para-muitos). Coleções, álbuns,
    // pastas e trilhas exibem um resumo das categorias das suas mídias para
    // indicar do que tratam. Trilhas são sequências ordenadas de mídias ou
    // transcrições, com marcação de concluído por item.
    const CATEGORY_DEFAULT_COLOR = '#6C8EF5';
    const CATEGORY_FILTER_NONE = '__none__';
    let categories = [];
    const categoryById = new Map();
    let categoryAssignments = { audio: {}, video: {} };
    let folderCategorySummary = {};
    let categoryLoadSeq = 0;
    let currentTrails = [];
    let currentTrail = null;
    let trailsLoaded = false;
    let categoryTarget = null;  // { mediaType, media, selected:Set }
    let trailTarget = null;     // { mediaType, media, trails:[] }
    let editingTrailId = null;

    const categoriesModal = new bootstrap.Modal(document.getElementById('categoriesModal'));
    const mediaCategoriesModal = new bootstrap.Modal(document.getElementById('mediaCategoriesModal'));
    const addToTrailModal = new bootstrap.Modal(document.getElementById('addToTrailModal'));
    const trailModal = new bootstrap.Modal(document.getElementById('trailModal'));

    function libraryRequest(method, path, body) {
        const opts = {
            url: `${API_BASE_URL}${path}`,
            method,
            headers: getAuthHeaders(),
        };
        if (body !== undefined) {
            opts.data = JSON.stringify(body);
            opts.contentType = 'application/json';
        }
        return $.ajax(opts);
    }

    function apiErrorMessage(error, fallback) {
        const detail = error && error.responseJSON && error.responseJSON.detail;
        return typeof detail === 'string' && detail ? detail : fallback;
    }

    function safeColor(color) {
        return /^#[0-9a-fA-F]{6}$/.test(color || '') ? color : CATEGORY_DEFAULT_COLOR;
    }

    function armConfirmButton($btn, onConfirm) {
        let armed = false;
        let timer = null;
        const original = $btn.html();
        const reset = () => {
            armed = false;
            clearTimeout(timer);
            $btn.html(original).removeClass('is-armed');
        };
        $btn.on('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            if (armed) {
                reset();
                onConfirm();
                return;
            }
            armed = true;
            const compact = $btn.hasClass('yd-action-btn');
            $btn.addClass('is-armed').html(compact
                ? '<i class="bi bi-check-lg"></i>'
                : '<i class="bi bi-check-lg me-1"></i>Confirmar');
            showToast('Clique de novo para confirmar', 'warning');
            timer = setTimeout(reset, 3000);
        });
    }

    // --- Dados de categorias ---

    function loadCategoryData() {
        if (!authToken) return Promise.resolve();
        const seq = ++categoryLoadSeq;
        return Promise.all([
            libraryRequest('GET', '/categories'),
            libraryRequest('GET', '/categories/assignments'),
            libraryRequest('GET', '/categories/by-folder'),
        ]).then(([cats, assignments, byFolder]) => {
            if (seq !== categoryLoadSeq) return;  // uma recarga mais nova venceu
            categories = Array.isArray(cats) ? cats : [];
            categoryById.clear();
            categories.forEach((c) => categoryById.set(c.id, c));
            categoryAssignments = {
                audio: (assignments && assignments.audio) || {},
                video: (assignments && assignments.video) || {},
            };
            folderCategorySummary = byFolder || {};
            populateCategoryFilters();
            refreshCategoryDisplays();
            if ($('#categoriesModal').hasClass('show')) renderCategoryManager();
        }).catch((error) => {
            console.warn('Could not load categories:', error);
        });
    }

    function mediaCategoryIds(mediaType, mediaId) {
        const ids = (categoryAssignments[mediaType] || {})[mediaId] || [];
        return ids.filter((id) => categoryById.has(id));
    }

    function categoryChip(cat, suffixHtml = '', title = '') {
        const tip = title || cat.name || '';
        return `<span class="yd-category-chip" style="--yd-chip-color: ${safeColor(cat.color)}" title="${escapeHtml(tip)}"><span class="yd-category-chip__dot" aria-hidden="true"></span><span class="yd-category-chip__name">${escapeHtml(cat.name || '')}</span>${suffixHtml}</span>`;
    }

    function mediaCategoryChipsInner(mediaType, mediaId) {
        return mediaCategoryIds(mediaType, mediaId)
            .map((id) => categoryById.get(id))
            .sort((a, b) => (a.name || '').localeCompare(b.name || '', 'pt-BR'))
            .map((cat) => categoryChip(cat))
            .join('');
    }

    function mediaCategoryChipsHtml(mediaType, mediaId) {
        const inner = mediaCategoryChipsInner(mediaType, mediaId);
        return `<div class="yd-category-chips" data-cat-media="${mediaType}:${escapeHtml(String(mediaId))}" ${inner ? '' : 'hidden'}>${inner}</div>`;
    }

    /** Resumo "do que trata": categorias das mídias de um contêiner, com contagem. */
    function categorySummaryInner(summary, max) {
        const entries = (summary || [])
            .map((entry) => {
                const known = categoryById.get(entry.id);
                if (categoryById.size && !known) return null;  // categoria excluída
                return { ...entry, ...(known ? { name: known.name, color: known.color } : {}) };
            })
            .filter(Boolean);
        const shown = entries.slice(0, max);
        const rest = entries.length - shown.length;
        const chips = shown.map((entry) => {
            const n = Number(entry.count) || 0;
            const title = `${entry.name}: ${n} mídia${n === 1 ? '' : 's'}`;
            return categoryChip(entry, `<span class="yd-category-chip__count">${n}</span>`, title);
        }).join('');
        const more = rest > 0
            ? `<span class="yd-category-chip yd-category-chip--more" title="${rest} outra${rest === 1 ? '' : 's'} categoria${rest === 1 ? '' : 's'}">+${rest}</span>`
            : '';
        return chips + more;
    }

    function folderCategorySummaryHtml(folderId, max = 3, extraClass = '') {
        const inner = categorySummaryInner(folderCategorySummary[folderId], max);
        return `<div class="yd-category-chips yd-category-chips--summary ${extraClass}" data-cat-folder="${escapeHtml(String(folderId))}" data-cat-max="${max}" ${inner ? '' : 'hidden'}>${inner}</div>`;
    }

    function trailCategorySummaryHtml(trail, max = 3, extraClass = '') {
        const inner = categorySummaryInner(trail.categories, max);
        return `<div class="yd-category-chips yd-category-chips--summary ${extraClass}" ${inner ? '' : 'hidden'}>${inner}</div>`;
    }

    /** Atualiza chips e resumos já desenhados, sem recarregar as listas. */
    function refreshCategoryDisplays() {
        $('[data-cat-media]').each(function() {
            const raw = this.getAttribute('data-cat-media') || '';
            const sep = raw.indexOf(':');
            const inner = mediaCategoryChipsInner(raw.slice(0, sep), raw.slice(sep + 1));
            $(this).html(inner).prop('hidden', !inner);
        });
        $('[data-cat-folder]').each(function() {
            const folderId = this.getAttribute('data-cat-folder');
            const max = Number(this.getAttribute('data-cat-max')) || 3;
            const inner = categorySummaryInner(folderCategorySummary[folderId], max);
            $(this).html(inner).prop('hidden', !inner);
        });
        // Filtros ativos dependem das marcações: redesenha as listas filtradas.
        if ($('#audioCategoryFilter').val()) {
            filterList(currentAudios, $('#searchAudioInput').val() || '', renderAudioList);
        }
        if ($('#videoCategoryFilter').val()) {
            renderVideoList(currentVideos, $('#searchVideoInput').val() || '');
        }
        if (transcriptionCategoryFilter) {
            refreshTranscriptionView({ keepScroll: true });
        }
    }

    function populateCategoryFilters() {
        ['#audioCategoryFilter', '#videoCategoryFilter', '#transcriptionCategoryFilter'].forEach((selector) => {
            const $select = $(selector);
            const previous = $select.val() || '';
            $select.empty()
                .append('<option value="">Todas as categorias</option>')
                .append(`<option value="${CATEGORY_FILTER_NONE}">Sem categoria</option>`);
            categories.forEach((cat) => {
                $select.append($('<option>').val(cat.id).text(cat.name));
            });
            const keep = previous === CATEGORY_FILTER_NONE || categoryById.has(previous);
            $select.val(keep ? previous : '');
            if (!keep && previous) $select.trigger('change');
        });
    }

    function applyCategoryFilter(mediaType, items, filterValue) {
        if (!filterValue) return items;
        return (items || []).filter((item) => matchesCategoryFilter(mediaType, item.id, filterValue));
    }

    function matchesCategoryFilter(mediaType, mediaId, filterValue) {
        if (!filterValue) return true;
        const ids = mediaCategoryIds(mediaType, mediaId);
        return filterValue === CATEGORY_FILTER_NONE ? ids.length === 0 : ids.includes(filterValue);
    }

    function categoryFilterLabel(filterValue) {
        if (filterValue === CATEGORY_FILTER_NONE) return 'sem categoria';
        const cat = categoryById.get(filterValue);
        return cat ? `na categoria "${cat.name}"` : 'nesta categoria';
    }

    function categoryFilterEmptyHtml(kindLabel, filterValue, selector) {
        return `
            <div class="yd-empty-state">
                <i class="bi bi-tag yd-empty-state__icon"></i>
                <p class="yd-empty-state__title">Nenhum ${kindLabel} ${escapeHtml(categoryFilterLabel(filterValue))}</p>
                <p class="yd-empty-state__desc">Marque itens pelo botão <i class="bi bi-tags"></i> ou escolha outra categoria.</p>
                <button type="button" class="btn btn-sm btn-outline-secondary mt-2" data-clear-category="${selector}">
                    <i class="bi bi-x-lg me-1"></i>Mostrar todas
                </button>
            </div>
        `;
    }

    $(document).on('click', '[data-clear-category]', function() {
        $($(this).attr('data-clear-category')).val('').trigger('change');
    });

    // --- Botões de categoria/trilha nas linhas de mídia ---

    function mediaLibraryButtonsHtml() {
        return `
            <button type="button" class="btn btn-sm btn-outline-secondary yd-action-btn js-media-categories" title="Categorias" aria-label="Categorias">
                <i class="bi bi-tags"></i>
            </button>
            <button type="button" class="btn btn-sm btn-outline-secondary yd-action-btn js-media-trail" title="Adicionar à trilha de estudo" aria-label="Adicionar à trilha de estudo">
                <i class="bi bi-signpost-split"></i>
            </button>
        `;
    }

    function bindMediaLibraryButtons($row, mediaType, media, defaultMode = 'media') {
        $row.find('.js-media-categories').on('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            openMediaCategoriesModal(mediaType, media);
        });
        $row.find('.js-media-trail').on('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            openAddToTrailModal(mediaType, media, defaultMode);
        });
        if (mediaType === 'video') {
            const $collectionBtn = $(`
                <button type="button" class="btn btn-sm btn-outline-secondary yd-action-btn js-media-collection" title="Adicionar à coleção" aria-label="Adicionar à coleção">
                    <i class="bi bi-collection-play"></i>
                </button>
            `);
            $row.find('.js-media-trail').first().after($collectionBtn);
            $collectionBtn.on('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                openAddToCollectionModal(media);
            });
        }
    }

    // --- Gerenciar categorias ---

    async function createCategory(name, color) {
        try {
            const created = await libraryRequest('POST', '/categories', { name, color: safeColor(color) });
            categories.push(created);
            categories.sort((a, b) => (a.name || '').localeCompare(b.name || '', 'pt-BR', { sensitivity: 'base' }));
            categoryById.set(created.id, created);
            populateCategoryFilters();
            loadCategoryData();
            return created;
        } catch (error) {
            if (error.status === 401) authenticate();
            showToast(apiErrorMessage(error, 'Erro ao criar categoria'), error.status === 409 ? 'warning' : 'error');
            return null;
        }
    }

    async function updateCategory(cat, changes, inputEl = null) {
        try {
            const updated = await libraryRequest('PUT', `/categories/${encodeURIComponent(cat.id)}`, changes);
            Object.assign(cat, updated);
            categoryById.set(cat.id, cat);
            populateCategoryFilters();
            refreshCategoryDisplays();
            loadCategoryData();
            if (currentTrail) renderTrailDetail();
            renderTrailGrid();
        } catch (error) {
            if (inputEl) inputEl.value = changes.name !== undefined ? cat.name : safeColor(cat.color);
            showToast(apiErrorMessage(error, 'Erro ao atualizar categoria'), error.status === 409 ? 'warning' : 'error');
        }
    }

    async function deleteCategory(cat) {
        try {
            await libraryRequest('DELETE', `/categories/${encodeURIComponent(cat.id)}`);
            showToast(`Categoria "${cat.name}" excluída`, 'success');
            await loadCategoryData();
            renderCategoryManager();
            if (currentTrail) reloadCurrentTrail();
            if (trailsLoaded) loadTrails({ silent: true });
        } catch (error) {
            showToast(apiErrorMessage(error, 'Erro ao excluir categoria'), 'error');
        }
    }

    function openCategoriesManager() {
        $('#categoryManagerName').val('');
        renderCategoryManager();
        categoriesModal.show();
        loadCategoryData();
    }

    function categoryUsageLabel(cat) {
        const parts = [];
        const a = cat.audio_count || 0;
        const v = cat.video_count || 0;
        if (a) parts.push(`${a} áudio${a === 1 ? '' : 's'}`);
        if (v) parts.push(`${v} vídeo${v === 1 ? '' : 's'}`);
        return parts.length ? parts.join(' · ') : 'sem mídias';
    }

    function renderCategoryManager() {
        const $list = $('#categoryManagerList').empty();
        if (!categories.length) {
            $list.html('<p class="text-secondary small mb-0">Nenhuma categoria ainda. Crie a primeira acima.</p>');
            return;
        }
        categories.forEach((cat) => {
            const row = $(`
                <div class="yd-category-row">
                    <input type="color" class="form-control form-control-color js-cat-color" value="${safeColor(cat.color)}" title="Cor da categoria" aria-label="Cor da categoria ${escapeHtml(cat.name)}">
                    <input type="text" class="form-control form-control-sm js-cat-name" maxlength="60" value="${escapeHtml(cat.name)}" aria-label="Nome da categoria">
                    <span class="yd-category-row__count">${escapeHtml(categoryUsageLabel(cat))}</span>
                    <button type="button" class="btn btn-sm btn-outline-danger yd-action-btn js-cat-delete" title="Excluir categoria (as mídias não são apagadas)">
                        <i class="bi bi-trash"></i>
                    </button>
                </div>
            `);
            row.find('.js-cat-color').on('change', (e) => updateCategory(cat, { color: e.target.value }, e.target));
            const $name = row.find('.js-cat-name');
            $name.on('keydown', (e) => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    e.target.blur();
                }
            });
            $name.on('blur', (e) => {
                const value = e.target.value.trim();
                if (!value) {
                    e.target.value = cat.name;
                    return;
                }
                if (value !== cat.name) updateCategory(cat, { name: value }, e.target);
            });
            armConfirmButton(row.find('.js-cat-delete'), () => deleteCategory(cat));
            $list.append(row);
        });
    }

    $('#categoryManagerForm').on('submit', async (e) => {
        e.preventDefault();
        const name = ($('#categoryManagerName').val() || '').trim();
        if (!name) return;
        const created = await createCategory(name, $('#categoryManagerColor').val());
        if (created) {
            $('#categoryManagerName').val('');
            renderCategoryManager();
        }
    });

    // --- Marcar categorias de uma mídia ---

    function openMediaCategoriesModal(mediaType, media) {
        if (!media || !media.id) return;
        categoryTarget = {
            mediaType,
            media,
            selected: new Set(mediaCategoryIds(mediaType, media.id)),
        };
        const kind = mediaType === 'video' ? 'Vídeo' : 'Áudio';
        $('#mediaCategoriesTitle').text(`${kind}: ${media.title || media.name || media.id}`);
        $('#mediaCategoriesQuickName').val('');
        renderMediaCategoriesList();
        mediaCategoriesModal.show();
    }

    function renderMediaCategoriesList() {
        const $list = $('#mediaCategoriesList').empty();
        if (!categoryTarget) return;
        if (!categories.length) {
            $list.html('<p class="text-secondary small mb-0">Nenhuma categoria criada ainda. Crie uma abaixo.</p>');
            return;
        }
        categories.forEach((cat) => {
            const inputId = `media-cat-${cat.id}`;
            const checked = categoryTarget.selected.has(cat.id);
            const row = $(`
                <label class="yd-category-option" for="${escapeHtml(inputId)}">
                    <input type="checkbox" class="form-check-input" id="${escapeHtml(inputId)}" ${checked ? 'checked' : ''}>
                    ${categoryChip(cat)}
                </label>
            `);
            row.find('input').on('change', (e) => {
                if (e.target.checked) categoryTarget.selected.add(cat.id);
                else categoryTarget.selected.delete(cat.id);
            });
            $list.append(row);
        });
    }

    $('#mediaCategoriesQuickForm').on('submit', async (e) => {
        e.preventDefault();
        const name = ($('#mediaCategoriesQuickName').val() || '').trim();
        if (!name || !categoryTarget) return;
        const created = await createCategory(name, $('#mediaCategoriesQuickColor').val());
        if (created && categoryTarget) {
            categoryTarget.selected.add(created.id);
            $('#mediaCategoriesQuickName').val('');
            renderMediaCategoriesList();
        }
    });

    $('#mediaCategoriesSaveBtn').on('click', async () => {
        if (!categoryTarget) return;
        const { mediaType, media } = categoryTarget;
        const ids = Array.from(categoryTarget.selected).filter((id) => categoryById.has(id));
        const $btn = $('#mediaCategoriesSaveBtn').prop('disabled', true);
        try {
            const result = await libraryRequest(
                'PUT',
                `/categories/assign/${mediaType}/${encodeURIComponent(media.id)}`,
                { category_ids: ids }
            );
            const saved = (result && result.category_ids) || ids;
            if (saved.length) categoryAssignments[mediaType][media.id] = saved;
            else delete categoryAssignments[mediaType][media.id];
            mediaCategoriesModal.hide();
            refreshCategoryDisplays();
            showToast('Categorias atualizadas', 'success');
            loadCategoryData();  // atualiza contagens e resumos de coleções/álbuns/pastas
            if (currentTrail) reloadCurrentTrail();
            if (trailsLoaded) loadTrails({ silent: true });
        } catch (error) {
            if (error.status === 401) authenticate();
            showToast(apiErrorMessage(error, 'Erro ao salvar categorias'), 'error');
        } finally {
            $btn.prop('disabled', false);
        }
    });

    // --- Adicionar a uma trilha ---

    function addToTrailMode() {
        return $('input[name="addToTrailMode"]:checked').val() === 'transcription' ? 'transcription' : 'media';
    }

    async function openAddToTrailModal(mediaType, media, defaultMode = 'media') {
        if (!media || !media.id) return;
        trailTarget = { mediaType, media, trails: [], loaded: false };
        const kind = mediaType === 'video' ? 'Vídeo' : 'Áudio';
        $('#addToTrailTitle').text(`${kind}: ${media.title || media.name || media.id}`);
        $(`input[name="addToTrailMode"][value="${defaultMode === 'transcription' ? 'transcription' : 'media'}"]`).prop('checked', true);
        $('#addToTrailQuickName').val('');
        $('#addToTrailList').html(`
            <div class="text-center py-3">
                <div class="spinner-border spinner-border-sm text-danger" role="status"><span class="visually-hidden">Carregando...</span></div>
            </div>
        `);
        renderAddToTrailHint();
        addToTrailModal.show();
        const target = trailTarget;
        try {
            const trails = await libraryRequest(
                'GET',
                `/trails?media_type=${mediaType}&media_id=${encodeURIComponent(media.id)}`
            );
            if (trailTarget !== target) return;
            target.trails = Array.isArray(trails) ? trails : [];
            target.loaded = true;
            renderAddToTrailList();
        } catch (error) {
            if (error.status === 401) authenticate();
            $('#addToTrailList').html('<p class="text-danger small mb-0">Não foi possível carregar as trilhas.</p>');
        }
    }

    function renderAddToTrailHint() {
        if (!trailTarget) return;
        const mode = addToTrailMode();
        const status = trailTarget.media.transcription_status;
        let hint = '';
        if (mode === 'transcription' && status !== 'ended') {
            hint = 'Esta mídia ainda não tem transcrição pronta. O item fica indisponível na trilha até ser transcrito.';
        } else if (mode === 'transcription') {
            hint = 'O item abrirá o texto da transcrição.';
        } else {
            hint = 'O item tocará a mídia.';
        }
        $('#addToTrailModeHint').text(hint);
    }

    function renderAddToTrailList() {
        renderAddToTrailHint();
        const $list = $('#addToTrailList').empty();
        if (!trailTarget || !trailTarget.loaded) return;
        const mode = addToTrailMode();
        if (!trailTarget.trails.length) {
            $list.html('<p class="text-secondary small mb-0">Nenhuma trilha ainda. Crie uma abaixo.</p>');
            return;
        }
        trailTarget.trails.forEach((trail) => {
            const already = (trail.contains || []).includes(mode);
            const n = Number(trail.item_count) || 0;
            const row = $(`
                <div class="list-group-item d-flex align-items-center gap-2 yd-add-trail-row">
                    <span class="yd-trail-dot" style="--yd-trail-color: ${safeColor(trail.color)}" aria-hidden="true"></span>
                    <div class="flex-grow-1 min-width-0">
                        <div class="fw-semibold text-truncate" title="${escapeHtml(trail.name)}">${escapeHtml(trail.name)}</div>
                        <div class="small text-secondary">${n} ite${n === 1 ? 'm' : 'ns'}</div>
                    </div>
                    ${already
                        ? '<span class="badge yd-badge yd-badge--ready"><i class="bi bi-check-lg me-1"></i>Adicionado</span>'
                        : '<button type="button" class="btn btn-sm btn-outline-danger js-add-to-trail"><i class="bi bi-plus-lg me-1"></i>Adicionar</button>'}
                </div>
            `);
            row.find('.js-add-to-trail').on('click', (e) => {
                $(e.currentTarget).prop('disabled', true);
                addMediaToTrail(trail, mode);
            });
            $list.append(row);
        });
    }

    $('input[name="addToTrailMode"]').on('change', renderAddToTrailList);

    async function addMediaToTrail(trail, mode) {
        if (!trailTarget) return;
        const { mediaType, media } = trailTarget;
        try {
            await libraryRequest('POST', `/trails/${encodeURIComponent(trail.id)}/items`, {
                media_type: mediaType,
                media_id: media.id,
                mode,
            });
            trail.contains = Array.from(new Set([...(trail.contains || []), mode]));
            trail.item_count = (trail.item_count || 0) + 1;
            showToast(`Adicionado à trilha "${trail.name}"`, 'success');
            if (currentTrail && currentTrail.id === trail.id) reloadCurrentTrail();
            if (trailsLoaded) loadTrails({ silent: true });
        } catch (error) {
            if (error.status === 409) {
                trail.contains = Array.from(new Set([...(trail.contains || []), mode]));
                showToast('Este item já está nesta trilha', 'info');
            } else {
                if (error.status === 401) authenticate();
                showToast(apiErrorMessage(error, 'Erro ao adicionar à trilha'), 'error');
            }
        }
        renderAddToTrailList();
    }

    $('#addToTrailQuickForm').on('submit', async (e) => {
        e.preventDefault();
        const name = ($('#addToTrailQuickName').val() || '').trim();
        if (!name || !trailTarget) return;
        try {
            const trail = await libraryRequest('POST', '/trails', { name });
            trail.contains = [];
            trailTarget.trails.unshift(trail);
            trailTarget.loaded = true;
            $('#addToTrailQuickName').val('');
            await addMediaToTrail(trail, addToTrailMode());
        } catch (error) {
            showToast(apiErrorMessage(error, 'Erro ao criar trilha'), 'error');
        }
    });

    // --- Coleções de vídeo: criar, editar, excluir, adicionar vídeos ---

    const collectionModal = new bootstrap.Modal(document.getElementById('collectionModal'));
    const addToCollectionModal = new bootstrap.Modal(document.getElementById('addToCollectionModal'));
    let editingCollection = null;
    let collectionTarget = null;

    function openCollectionModal(folder = null) {
        editingCollection = folder;
        $('#collectionModalLabelText').text(folder ? 'Editar coleção' : 'Nova coleção');
        $('#collectionName').val(folder ? (folder.name || '') : '');
        $('#collectionDescription').val(folder ? (folder.description || '') : '');
        $('#collectionModalHint').toggleClass('d-none', !!folder);
        collectionModal.show();
        setTimeout(() => $('#collectionName').trigger('focus'), 250);
    }

    function createCollection(name, description = null) {
        return libraryRequest('POST', '/folders', { name, description, kind: 'playlist' });
    }

    async function saveCollection() {
        const name = ($('#collectionName').val() || '').trim();
        if (!name) {
            showToast('Informe o nome da coleção', 'warning');
            return;
        }
        const description = ($('#collectionDescription').val() || '').trim();
        const $btn = $('#saveCollectionBtn').prop('disabled', true);
        try {
            if (editingCollection) {
                await libraryRequest('PUT', `/folders/${encodeURIComponent(editingCollection.id)}`, {
                    name,
                    description,
                });
                collectionModal.hide();
                showToast('Coleção atualizada', 'success');
                await loadVideoList();
            } else {
                const folder = await createCollection(name, description || null);
                collectionModal.hide();
                showToast(`Coleção "${folder.name}" criada`, 'success');
                await loadVideoList();
                openCollectionById(folder.id, { mount: 'videos' });
            }
        } catch (error) {
            if (error.status === 401) authenticate();
            showToast(apiErrorMessage(error, 'Erro ao salvar coleção'), 'error');
        } finally {
            $btn.prop('disabled', false);
        }
    }

    async function deleteCollection(folder) {
        try {
            await libraryRequest('DELETE', `/folders/${encodeURIComponent(folder.id)}?force=true`);
            showToast(`Coleção "${folder.name}" excluída. Os vídeos continuam em Avulsos.`, 'success');
            if (currentCollection && currentCollection.folder && currentCollection.folder.id === folder.id) {
                currentCollection = null;
            }
            showVideosLibraryView();
            loadVideoList();
            loadCategoryData();  // resumos por pasta mudam
        } catch (error) {
            if (error.status === 401) authenticate();
            showToast(apiErrorMessage(error, 'Erro ao excluir coleção'), 'error');
        }
    }

    function collectionEpisodeCount(folderId) {
        return (currentVideos || []).filter((v) => v.folder_id === folderId).length;
    }

    async function openAddToCollectionModal(video) {
        if (!video || !video.id) return;
        // A lista de vídeos tem a pasta mais recente do vídeo.
        const fresh = (currentVideos || []).find((v) => v.id === video.id) || video;
        collectionTarget = { video: fresh, folders: [], loaded: false };
        $('#addToCollectionTitle').text(`Vídeo: ${fresh.title || fresh.name || fresh.id}`);
        $('#addToCollectionQuickName').val('');
        $('#addToCollectionList').html(`
            <div class="text-center py-3">
                <div class="spinner-border spinner-border-sm text-danger" role="status"><span class="visually-hidden">Carregando...</span></div>
            </div>
        `);
        renderAddToCollectionHint();
        addToCollectionModal.show();
        const target = collectionTarget;
        try {
            const folders = await libraryRequest('GET', '/folders?tree=false');
            if (collectionTarget !== target) return;
            target.folders = (Array.isArray(folders) ? folders : []).filter((f) => f && f.kind === 'playlist');
            videoCollectionFolders = target.folders;
            target.loaded = true;
            renderAddToCollectionList();
        } catch (error) {
            if (error.status === 401) authenticate();
            $('#addToCollectionList').html('<p class="text-danger small mb-0">Não foi possível carregar as coleções.</p>');
        }
    }

    function renderAddToCollectionHint() {
        if (!collectionTarget) return;
        const v = collectionTarget.video;
        const inCollection = v.folder_kind === 'playlist' && v.folder_id;
        const where = escapeHtml(v.folder_name || '');
        let hint;
        if (inCollection) {
            hint = `Está na coleção <strong>${where}</strong>. Escolha outra para mover o vídeo, ou tire-o da coleção.`;
        } else if (v.folder_id) {
            hint = `<i class="bi bi-exclamation-triangle text-warning me-1"></i>Está na pasta <strong>${where}</strong>. Um vídeo fica em um só lugar: ao entrar numa coleção, ele sai dessa pasta.`;
        } else {
            hint = 'O vídeo entra como último episódio da coleção.';
        }
        $('#addToCollectionHint').html(hint);
        $('#removeFromCollectionBtn').toggleClass('d-none', !inCollection);
    }

    function renderAddToCollectionList() {
        renderAddToCollectionHint();
        const $list = $('#addToCollectionList').empty();
        if (!collectionTarget || !collectionTarget.loaded) return;
        const v = collectionTarget.video;
        const inCollection = v.folder_kind === 'playlist' && v.folder_id;
        if (!collectionTarget.folders.length) {
            $list.html('<p class="text-secondary small mb-0">Nenhuma coleção ainda. Crie uma abaixo.</p>');
            return;
        }
        collectionTarget.folders
            .slice()
            .sort((a, b) => (a.name || '').localeCompare(b.name || '', 'pt-BR', { sensitivity: 'base' }))
            .forEach((folder) => {
                const current = folder.id === v.folder_id;
                const n = collectionEpisodeCount(folder.id);
                const row = $(`
                    <div class="list-group-item d-flex align-items-center gap-2">
                        <i class="bi bi-collection-play text-secondary" aria-hidden="true"></i>
                        <div class="flex-grow-1 min-width-0">
                            <div class="fw-semibold text-truncate" title="${escapeHtml(folder.name || '')}">${escapeHtml(folder.name || 'Coleção')}</div>
                            <div class="small text-secondary">${n ? videoCountLabel(n) : 'Vazia'}</div>
                        </div>
                        ${current
                            ? '<span class="badge yd-badge yd-badge--ready"><i class="bi bi-check-lg me-1"></i>Está aqui</span>'
                            : `<button type="button" class="btn btn-sm btn-outline-danger js-add-to-collection"><i class="bi bi-plus-lg me-1"></i>${inCollection ? 'Mover' : 'Adicionar'}</button>`}
                    </div>
                `);
                row.find('.js-add-to-collection').on('click', (e) => {
                    $(e.currentTarget).prop('disabled', true);
                    moveVideoToCollection(folder);
                });
                $list.append(row);
            });
    }

    async function moveVideoToCollection(folder) {
        if (!collectionTarget) return;
        const { video } = collectionTarget;
        try {
            await libraryRequest('PUT', `/video/${encodeURIComponent(video.id)}/folder`, {
                folder_id: folder ? folder.id : null,
            });
            addToCollectionModal.hide();
            showToast(folder ? `Adicionado à coleção "${folder.name}"` : 'Vídeo tirado da coleção', 'success');
            await loadVideoList();  // também atualiza a coleção aberta
            loadCategoryData();  // resumos por pasta mudam
            if (currentFolderId) loadFolderItems(currentFolderId);
        } catch (error) {
            if (error.status === 401) authenticate();
            showToast(apiErrorMessage(error, 'Erro ao mover o vídeo'), 'error');
            renderAddToCollectionList();
        }
    }

    $('#createCollectionBtn').on('click', () => openCollectionModal());
    $('#collectionForm').on('submit', (e) => {
        e.preventDefault();
        saveCollection();
    });
    $('#saveCollectionBtn').on('click', saveCollection);
    $('#removeFromCollectionBtn').on('click', () => moveVideoToCollection(null));
    $('#addToCollectionQuickForm').on('submit', async (e) => {
        e.preventDefault();
        const name = ($('#addToCollectionQuickName').val() || '').trim();
        if (!name || !collectionTarget) return;
        try {
            const folder = await createCollection(name);
            videoCollectionFolders = [...videoCollectionFolders, folder];
            await moveVideoToCollection(folder);
        } catch (error) {
            if (error.status === 401) authenticate();
            showToast(apiErrorMessage(error, 'Erro ao criar coleção'), 'error');
        }
    });

    // --- Aba Trilhas ---

    function showTrailsLibrary() {
        currentTrail = null;
        $('#trailDetailView').addClass('d-none');
        $('#trailsLibraryView').removeClass('d-none');
        renderTrailGrid();
    }

    function showTrailDetailView() {
        $('#trailsLibraryView').addClass('d-none');
        $('#trailDetailView').removeClass('d-none');
    }

    async function loadTrails(opts = {}) {
        const { silent = false } = opts;
        if (!authToken) {
            await authenticate();
            return;
        }
        try {
            const trails = await libraryRequest('GET', '/trails');
            currentTrails = Array.isArray(trails) ? trails : [];
            trailsLoaded = true;
            renderTrailGrid();
        } catch (error) {
            console.error('Error loading trails:', error);
            if (error.status === 401) {
                authenticate();
                return;
            }
            if (!silent) {
                showToast('Erro ao carregar trilhas', 'error');
                $('#trailGrid').html(`
                    <div class="yd-empty-state" style="grid-column: 1 / -1;">
                        <i class="bi bi-exclamation-triangle yd-empty-state__icon"></i>
                        <p class="yd-empty-state__title">Não foi possível carregar as trilhas</p>
                    </div>
                `);
            }
        }
    }

    function trailProgress(trail) {
        const total = Number(trail.item_count) || 0;
        const done = Number(trail.completed_count) || 0;
        return { total, done, pct: total ? Math.round((done / total) * 100) : 0 };
    }

    function trailProgressHtml(trail) {
        const { total, done, pct } = trailProgress(trail);
        const label = total
            ? `${done} de ${total} concluído${total === 1 ? '' : 's'} · ${pct}%`
            : 'Nenhum item ainda';
        return `
            <div class="yd-trail-progress" title="${escapeHtml(label)}">
                <div class="yd-trail-progress__bar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100" aria-label="Progresso da trilha">
                    <span style="width: ${pct}%"></span>
                </div>
                <span class="yd-trail-progress__label">${escapeHtml(label)}</span>
            </div>
        `;
    }

    function trailMatchesSearch(trail, term) {
        const names = (trail.categories || []).map((c) => (categoryById.get(c.id) || c).name);
        return [trail.name, trail.description, ...names]
            .some((value) => typeof value === 'string' && value.toLowerCase().includes(term));
    }

    function renderTrailGrid() {
        const $grid = $('#trailGrid');
        if (!$grid.length || !trailsLoaded) return;
        $grid.empty();
        const rawTerm = ($('#searchTrailsInput').val() || '').trim();
        const term = rawTerm.toLowerCase();
        const trails = term ? currentTrails.filter((t) => trailMatchesSearch(t, term)) : currentTrails;

        if (!trails.length) {
            if (term) {
                $grid.html(`
                    <div class="yd-empty-state" style="grid-column: 1 / -1;">
                        <i class="bi bi-search yd-empty-state__icon"></i>
                        <p class="yd-empty-state__title">Nenhuma trilha para "${escapeHtml(rawTerm)}"</p>
                        <p class="yd-empty-state__desc">A busca considera nome, descrição e categorias.</p>
                    </div>
                `);
                return;
            }
            $grid.html(`
                <div class="yd-empty-state" style="grid-column: 1 / -1;">
                    <i class="bi bi-signpost-split yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Nenhuma trilha de estudo ainda</p>
                    <p class="yd-empty-state__desc">Crie uma trilha e adicione vídeos, áudios e transcrições pelo botão <i class="bi bi-signpost-split"></i> nas outras abas.</p>
                </div>
            `);
            return;
        }

        trails.forEach((trail) => {
            const titleHtml = term ? highlightText(trail.name || '', rawTerm) : escapeHtml(trail.name || '');
            const card = $(`
                <button type="button" class="yd-trail-card" style="--yd-trail-color: ${safeColor(trail.color)}" data-id="${escapeHtml(trail.id)}">
                    <span class="yd-trail-card__accent" aria-hidden="true"></span>
                    <p class="yd-trail-card__eyebrow"><i class="bi bi-signpost-split me-1"></i>Trilha</p>
                    <div class="yd-trail-card__title" title="${escapeHtml(trail.name || '')}">${titleHtml}</div>
                    ${trail.description ? `<p class="yd-trail-card__desc">${escapeHtml(trail.description)}</p>` : ''}
                    ${trailCategorySummaryHtml(trail, 3)}
                    ${trailProgressHtml(trail)}
                </button>
            `);
            card.on('click', () => openTrail(trail.id));
            $grid.append(card);
        });
    }

    async function openTrail(trailId) {
        try {
            const trail = await libraryRequest('GET', `/trails/${encodeURIComponent(trailId)}`);
            currentTrail = trail;
            syncTrailSummary(trail);
            renderTrailDetail();
            showTrailDetailView();
        } catch (error) {
            if (error.status === 401) authenticate();
            showToast(apiErrorMessage(error, 'Erro ao abrir trilha'), 'error');
        }
    }

    async function reloadCurrentTrail() {
        if (!currentTrail) return;
        const id = currentTrail.id;
        try {
            const trail = await libraryRequest('GET', `/trails/${encodeURIComponent(id)}`);
            if (!currentTrail || currentTrail.id !== id) return;
            currentTrail = trail;
            syncTrailSummary(trail);
            renderTrailDetail();
        } catch (error) {
            if (error.status === 404) {
                showToast('Esta trilha não existe mais', 'warning');
                showTrailsLibrary();
                loadTrails({ silent: true });
            }
        }
    }

    /** Mantém o card da biblioteca em dia com o detalhe aberto. */
    function syncTrailSummary(trail) {
        const { items, ...summary } = trail;
        const idx = currentTrails.findIndex((t) => t.id === trail.id);
        if (idx >= 0) currentTrails[idx] = { ...currentTrails[idx], ...summary };
        else currentTrails.unshift(summary);
    }

    function trailItemTitle(item) {
        if (!item.media) return 'Mídia removida';
        return item.media.title || item.media.name || item.media_id;
    }

    function trailItemType(item) {
        if (item.mode === 'transcription') {
            return { label: 'Transcrição', icon: 'bi-file-text', cls: 'transcription' };
        }
        if (item.media_type === 'video') {
            return { label: 'Vídeo', icon: 'bi-camera-video', cls: 'video' };
        }
        return { label: 'Áudio', icon: 'bi-music-note-beamed', cls: 'audio' };
    }

    /** Pode abrir agora? Devolve { ok, reason }. */
    function trailItemState(item) {
        const media = item.media;
        if (!media) return { ok: false, reason: 'Mídia removida' };
        if (item.mode === 'transcription') {
            if (item.available) return { ok: true, reason: '' };
            const st = media.transcription_status;
            if (st === 'started' || st === 'queued') return { ok: false, reason: 'Transcrevendo…' };
            return { ok: false, reason: 'Transcrição indisponível' };
        }
        if (media.download_status && media.download_status !== 'ready') {
            return { ok: false, reason: 'Download pendente' };
        }
        return { ok: true, reason: '' };
    }

    function openTrailItem(item) {
        const state = trailItemState(item);
        if (!state.ok) {
            showToast(state.reason, 'warning');
            return;
        }
        const media = item.media;
        if (item.mode === 'transcription') {
            viewTranscription(media.id, media.title || media.name, media.name, item.media_type);
        } else if (item.media_type === 'video') {
            playFromTranscriptionItem({ ...media, mediaType: 'video' });
        } else {
            playAudio(media);
        }
    }

    function renderTrailDetail() {
        const trail = currentTrail;
        const $root = $('#trailDetail');
        if (!trail) {
            $root.empty();
            return;
        }
        const items = (trail.items || []).slice().sort((a, b) => (a.position || 0) - (b.position || 0));
        trail.items = items;
        const nextItem = items.find((it) => !it.completed && trailItemState(it).ok);

        const hero = $(`
            <div class="yd-trail-hero card mb-3" style="--yd-trail-color: ${safeColor(trail.color)}">
                <div class="card-body">
                    <p class="yd-trail-card__eyebrow mb-1"><i class="bi bi-signpost-split me-1"></i>Trilha de estudo</p>
                    <h3 class="yd-trail-hero__title mb-1">${escapeHtml(trail.name || '')}</h3>
                    ${trail.description ? `<p class="yd-trail-hero__desc">${escapeHtml(trail.description)}</p>` : ''}
                    ${trailCategorySummaryHtml(trail, 12, 'mb-3')}
                    ${trailProgressHtml({ ...trail, item_count: items.length, completed_count: items.filter((i) => i.completed).length })}
                    <div class="d-flex flex-wrap gap-2 mt-3">
                        <button type="button" class="btn btn-danger js-trail-continue" ${nextItem ? '' : 'disabled'}>
                            <i class="bi bi-play-fill me-1"></i>${items.some((i) => i.completed) ? 'Continuar' : 'Começar'}
                        </button>
                        <button type="button" class="btn btn-outline-secondary js-trail-edit">
                            <i class="bi bi-pencil me-1"></i>Editar
                        </button>
                        <button type="button" class="btn btn-outline-danger js-trail-delete">
                            <i class="bi bi-trash me-1"></i>Excluir trilha
                        </button>
                    </div>
                </div>
            </div>
        `);
        hero.find('.js-trail-continue').on('click', () => {
            if (nextItem) openTrailItem(nextItem);
        });
        hero.find('.js-trail-edit').on('click', () => openTrailModal(trail));
        armConfirmButton(hero.find('.js-trail-delete'), () => deleteTrail(trail));

        const listCard = $('<div class="card"></div>');
        const list = $('<div class="list-group list-group-flush" id="trailItemList"></div>');
        if (!items.length) {
            list.html(`
                <div class="yd-empty-state">
                    <i class="bi bi-signpost-split yd-empty-state__icon"></i>
                    <p class="yd-empty-state__title">Esta trilha ainda não tem itens</p>
                    <p class="yd-empty-state__desc">Use o botão <i class="bi bi-signpost-split"></i> em qualquer áudio, vídeo, faixa de álbum, episódio ou transcrição para adicioná-lo aqui.</p>
                </div>
            `);
        }
        items.forEach((item, index) => {
            list.append(buildTrailItemRow(item, index, items.length));
        });
        listCard.append(list);
        $root.empty().append(hero, listCard);
    }

    function buildTrailItemRow(item, index, total) {
        const type = trailItemType(item);
        const state = trailItemState(item);
        const media = item.media;
        const sub = [];
        if (media && media.duration) sub.push(`<span><i class="bi bi-clock me-1"></i>${formatDuration(media.duration)}</span>`);
        if (media && media.folder_name) sub.push(`<span><i class="bi bi-collection me-1"></i>${escapeHtml(media.folder_name)}</span>`);
        if (item.completed && item.completed_at) sub.push(`<span><i class="bi bi-check2-circle me-1"></i>Concluído em ${escapeHtml(formatDate(item.completed_at))}</span>`);
        const extras = media && item.mode === 'media'
            ? `${playCountBadge(item.media_type, media)}${item.media_type === 'video' ? watchProgressHtml(media) : ''}`
            : '';
        const reasonBadge = state.ok ? '' : `<span class="yd-badge yd-badge--pending">${escapeHtml(state.reason)}</span>`;
        const openLabel = item.mode === 'transcription' ? 'Ler transcrição' : 'Reproduzir';
        const openIcon = item.mode === 'transcription' ? 'bi-book' : 'bi-play-fill';

        const row = $(`
            <div class="yd-trail-item ${item.completed ? 'is-done' : ''} ${state.ok ? '' : 'is-unavailable'}" data-id="${escapeHtml(item.id)}">
                <input type="checkbox" class="form-check-input yd-trail-item__check" ${item.completed ? 'checked' : ''}
                       title="${item.completed ? 'Desmarcar concluído' : 'Marcar como concluído'}" aria-label="Concluído">
                <span class="yd-trail-item__num">${index + 1}</span>
                <span class="yd-trail-item__type yd-trail-item__type--${type.cls}" title="${type.label}">
                    <i class="bi ${type.icon}"></i><span class="d-none d-sm-inline ms-1">${type.label}</span>
                </span>
                <div class="yd-trail-item__meta">
                    <span class="yd-trail-item__title" title="${escapeHtml(trailItemTitle(item))}">${escapeHtml(trailItemTitle(item))}</span>
                    <div class="yd-trail-item__sub">${sub.join('')}${extras}${reasonBadge}</div>
                    ${media ? mediaCategoryChipsHtml(item.media_type, media.id) : ''}
                    <div class="yd-trail-item__note" ${item.note ? '' : 'hidden'}><i class="bi bi-journal-text me-1"></i><span class="js-note-text">${escapeHtml(item.note || '')}</span></div>
                    <div class="yd-trail-item__note-editor" hidden>
                        <textarea class="form-control form-control-sm" rows="3" maxlength="2000" placeholder="Anotações sobre este item...">${escapeHtml(item.note || '')}</textarea>
                        <div class="d-flex gap-2 mt-2">
                            <button type="button" class="btn btn-sm btn-danger js-note-save">Salvar nota</button>
                            <button type="button" class="btn btn-sm btn-outline-secondary js-note-cancel">Cancelar</button>
                        </div>
                    </div>
                </div>
                <div class="yd-action-group">
                    <button type="button" class="btn btn-sm btn-danger yd-action-btn js-trail-open" ${state.ok ? '' : 'disabled'} title="${openLabel}" aria-label="${openLabel}">
                        <i class="bi ${openIcon}"></i>
                    </button>
                    <button type="button" class="btn btn-sm btn-outline-secondary yd-action-btn js-trail-note" title="Anotação" aria-label="Anotação">
                        <i class="bi bi-journal-text"></i>
                    </button>
                    <button type="button" class="btn btn-sm btn-outline-secondary yd-action-btn js-trail-up" ${index === 0 ? 'disabled' : ''} title="Subir" aria-label="Subir">
                        <i class="bi bi-arrow-up"></i>
                    </button>
                    <button type="button" class="btn btn-sm btn-outline-secondary yd-action-btn js-trail-down" ${index === total - 1 ? 'disabled' : ''} title="Descer" aria-label="Descer">
                        <i class="bi bi-arrow-down"></i>
                    </button>
                    <button type="button" class="btn btn-sm btn-outline-danger yd-action-btn js-trail-remove" title="Remover da trilha" aria-label="Remover da trilha">
                        <i class="bi bi-x-lg"></i>
                    </button>
                </div>
            </div>
        `);

        row.find('.yd-trail-item__check').on('change', (e) => setTrailItemCompleted(item, e.target.checked));
        row.find('.js-trail-open').on('click', () => openTrailItem(item));
        row.find('.yd-trail-item__title').on('click', () => openTrailItem(item));
        row.find('.js-trail-up').on('click', () => moveTrailItem(index, -1));
        row.find('.js-trail-down').on('click', () => moveTrailItem(index, 1));
        armConfirmButton(row.find('.js-trail-remove'), () => removeTrailItem(item));

        const $editor = row.find('.yd-trail-item__note-editor');
        row.find('.js-trail-note').on('click', () => {
            const opening = $editor.prop('hidden');
            $editor.prop('hidden', !opening);
            if (opening) $editor.find('textarea').trigger('focus');
        });
        row.find('.js-note-cancel').on('click', () => {
            $editor.find('textarea').val(item.note || '');
            $editor.prop('hidden', true);
        });
        row.find('.js-note-save').on('click', () => {
            const value = ($editor.find('textarea').val() || '').trim();
            saveTrailItemNote(item, value || null);
        });
        return row;
    }

    async function updateTrailItem(item, changes, errorMessage) {
        if (!currentTrail) return;
        try {
            const updated = await libraryRequest(
                'PUT',
                `/trails/${encodeURIComponent(currentTrail.id)}/items/${encodeURIComponent(item.id)}`,
                changes
            );
            Object.assign(item, updated);
            currentTrail.completed_count = (currentTrail.items || []).filter((i) => i.completed).length;
            syncTrailSummary(currentTrail);
        } catch (error) {
            if (error.status === 401) authenticate();
            showToast(apiErrorMessage(error, errorMessage), 'error');
        }
        renderTrailDetail();
    }

    function setTrailItemCompleted(item, completed) {
        return updateTrailItem(item, { completed }, 'Erro ao atualizar item');
    }

    function saveTrailItemNote(item, note) {
        return updateTrailItem(item, { note }, 'Erro ao salvar anotação');
    }

    async function moveTrailItem(index, delta) {
        if (!currentTrail) return;
        const previous = currentTrail.items.slice();
        const items = previous.slice();
        const target = index + delta;
        if (target < 0 || target >= items.length) return;
        [items[index], items[target]] = [items[target], items[index]];
        currentTrail.items = items.map((it, i) => ({ ...it, position: i }));
        renderTrailDetail();
        try {
            const trail = await libraryRequest('PUT', `/trails/${encodeURIComponent(currentTrail.id)}/order`, {
                item_ids: items.map((it) => it.id),
            });
            currentTrail = trail;
            syncTrailSummary(trail);
            renderTrailDetail();
        } catch (error) {
            currentTrail.items = previous;
            renderTrailDetail();
            showToast(apiErrorMessage(error, 'Erro ao reordenar a trilha'), 'error');
            reloadCurrentTrail();
        }
    }

    async function removeTrailItem(item) {
        if (!currentTrail) return;
        try {
            await libraryRequest(
                'DELETE',
                `/trails/${encodeURIComponent(currentTrail.id)}/items/${encodeURIComponent(item.id)}`
            );
            showToast('Item removido da trilha', 'success');
        } catch (error) {
            showToast(apiErrorMessage(error, 'Erro ao remover item'), 'error');
        }
        reloadCurrentTrail();
    }

    async function deleteTrail(trail) {
        try {
            await libraryRequest('DELETE', `/trails/${encodeURIComponent(trail.id)}`);
            currentTrails = currentTrails.filter((t) => t.id !== trail.id);
            showToast(`Trilha "${trail.name}" excluída`, 'success');
            showTrailsLibrary();
        } catch (error) {
            showToast(apiErrorMessage(error, 'Erro ao excluir trilha'), 'error');
        }
    }

    function openTrailModal(trail = null) {
        editingTrailId = trail ? trail.id : null;
        $('#trailModalLabelText').text(trail ? 'Editar trilha' : 'Nova trilha');
        $('#trailName').val(trail ? trail.name : '');
        $('#trailDescription').val(trail ? (trail.description || '') : '');
        $('#trailColor').val(trail ? safeColor(trail.color) : '#E63946');
        trailModal.show();
        setTimeout(() => $('#trailName').trigger('focus'), 250);
    }

    async function saveTrail() {
        const name = ($('#trailName').val() || '').trim();
        if (!name) {
            showToast('Informe o nome da trilha', 'warning');
            return;
        }
        const body = {
            name,
            description: ($('#trailDescription').val() || '').trim() || null,
            color: safeColor($('#trailColor').val()),
        };
        const $btn = $('#saveTrailBtn').prop('disabled', true);
        try {
            if (editingTrailId) {
                const trail = await libraryRequest('PUT', `/trails/${encodeURIComponent(editingTrailId)}`, body);
                if (currentTrail && currentTrail.id === trail.id) currentTrail = trail;
                syncTrailSummary(trail);
                renderTrailDetail();
                showToast('Trilha atualizada', 'success');
            } else {
                const trail = await libraryRequest('POST', '/trails', body);
                trailsLoaded = true;
                syncTrailSummary(trail);
                currentTrail = trail;
                renderTrailDetail();
                showTrailDetailView();
                showToast('Trilha criada', 'success');
            }
            trailModal.hide();
        } catch (error) {
            if (error.status === 401) authenticate();
            showToast(apiErrorMessage(error, 'Erro ao salvar trilha'), 'error');
        } finally {
            $btn.prop('disabled', false);
        }
    }

    $('#trailForm').on('submit', (e) => {
        e.preventDefault();
        saveTrail();
    });
    $('#saveTrailBtn').on('click', saveTrail);
    $('#createTrailBtn').on('click', () => openTrailModal());
    $('#trailBackBtn').on('click', () => {
        showTrailsLibrary();
        loadTrails({ silent: true });
    });
    $('#refreshTrailsBtn').on('click', () => {
        loadTrails();
        if (currentTrail) reloadCurrentTrail();
    });
    let trailSearchTimeout;
    $('#searchTrailsInput').on('input', function() {
        clearTimeout(trailSearchTimeout);
        syncClearButton(this);
        trailSearchTimeout = setTimeout(renderTrailGrid, 200);
    });
    $('#manageCategoriesAudioBtn, #manageCategoriesVideoBtn, #trailsManageCategoriesBtn')
        .on('click', openCategoriesManager);
    $('#audioCategoryFilter').on('change', () => {
        filterList(currentAudios, $('#searchAudioInput').val() || '', renderAudioList);
    });
    $('#videoCategoryFilter').on('change', () => {
        if (collectionOpenOnVideos) showVideosLibraryView();
        renderVideoList(currentVideos, $('#searchVideoInput').val() || '');
    });

    // ========================================
    // Event Listeners
    // ========================================

    // Download buttons
    $('#downloadAudioBtn').on('click', downloadAudio);
    $('#downloadVideoBtn').on('click', downloadVideo);

    $('#audioUrl').on('input', syncAddToAlbumBlock);
    $('#addToAlbum').on('change', function() {
        const checked = $(this).is(':checked');
        setAddToAlbumSelectVisible(checked);
        if (!checked) return;
        if (!currentAlbums.length) {
            loadAlbums();
        } else {
            populateAddToAlbumSelect();
        }
    });
    syncAddToAlbumBlock();

    // Refresh buttons
    $('#refreshAudioBtn').on('click', () => {
        loadAudioList();
        showToast('Lista de áudios atualizada', 'info');
    });

    $('#refreshVideoBtn').on('click', () => {
        loadVideoList();
        showToast('Lista de vídeos atualizada', 'info');
    });

    restoreListSort('audioSort', AUDIO_SORT_KEY);
    $('#audioSort').on('change', function() {
        const mode = LIST_SORTS.has(this.value) ? this.value : 'default';
        this.value = mode;
        persistListSort(AUDIO_SORT_KEY, mode);
        filterList(currentAudios, $('#searchAudioInput').val() || '', renderAudioList);
    });

    restoreListSort('videoSort', VIDEO_SORT_KEY);
    $('#videoSort').on('change', function() {
        const mode = LIST_SORTS.has(this.value) ? this.value : 'default';
        this.value = mode;
        persistListSort(VIDEO_SORT_KEY, mode);
        renderVideoList(currentVideos, $('#searchVideoInput').val() || '');
    });

    $('#mostPlayedAudioBtn').on('click', () => openMostPlayedModal('audio'));
    $('#mostPlayedVideoBtn').on('click', () => openMostPlayedModal('video'));

    $('#collectionBackBtn').on('click', () => {
        showVideosLibraryView();
        const searchTerm = $('#searchVideoInput').val() || '';
        renderVideoList(currentVideos, searchTerm);
    });

    // Search inputs
    function syncClearButton(inputEl) {
        const $input = $(inputEl);
        const hasValue = !!$input.val();
        $(`.yd-search-clear[data-target="#${$input.attr('id')}"]`).prop('hidden', !hasValue);
    }

    let audioSearchTimeout;
    $('#searchAudioInput').on('input', function() {
        clearTimeout(audioSearchTimeout);
        const searchTerm = $(this).val();
        syncClearButton(this);
        audioSearchTimeout = setTimeout(() => {
            filterList(currentAudios, searchTerm, renderAudioList);
        }, 300);
    });

    let videoSearchTimeout;
    $('#searchVideoInput').on('input', function() {
        clearTimeout(videoSearchTimeout);
        const searchTerm = $(this).val();
        syncClearButton(this);
        videoSearchTimeout = setTimeout(() => {
            if (collectionOpenOnVideos) {
                showVideosLibraryView();
            }
            renderVideoList(currentVideos, searchTerm);
        }, 300);
    });

    let albumSearchTimeout;
    $('#searchAlbumsInput').on('input', function() {
        clearTimeout(albumSearchTimeout);
        const searchTerm = $(this).val();
        syncClearButton(this);
        albumSearchTimeout = setTimeout(() => {
            applyAlbumSearch(searchTerm);
        }, 300);
    });

    let albumTrackSearchTimeout;
    $('#searchAlbumTracksInput').on('input', function() {
        clearTimeout(albumTrackSearchTimeout);
        const searchTerm = $(this).val();
        syncClearButton(this);
        albumTrackSearchTimeout = setTimeout(() => {
            applyAlbumTrackSearch(searchTerm);
        }, 300);
    });

    restoreAlbumTrackSort();
    $('#albumTrackSort').on('change', function() {
        const mode = ALBUM_TRACK_SORTS.has(this.value) ? this.value : 'track';
        this.value = mode;
        persistAlbumTrackSort(mode);
        const currentId = queueIndex >= 0 && albumQueue[queueIndex]
            ? albumQueue[queueIndex].id
            : null;
        if (currentId && playerQueueSource && playerQueueSource.kind === 'album') {
            buildAlbumQueue(currentId, { keepCurrentPlaying: albumShuffle });
        }
        applyAlbumTrackSearch($('#searchAlbumTracksInput').val() || '');
    });

    // Click-to-play a partir do item de Transcrições.
    // Troca para a aba correspondente (Áudios ou Vídeos) e dispara o player.
    // Reproveita as funções existentes playAudio/playVideo — não duplica lógica.
    function playFromTranscriptionItem(media) {
        const isAudio = media.mediaType === 'audio';
        const targetTabId = isAudio ? '#audio-tab' : '#video-tab';
        const tabEl = document.querySelector(targetTabId);
        if (!tabEl) return;

        // Acompanha o evento "shown" para garantir que o pane esteja visível
        // antes de chamar o player (necessário no caso de vídeo, cujo overlay
        // de loading reside no DOM do pane).
        const onShown = () => {
            tabEl.removeEventListener('shown.bs.tab', onShown);
            if (isAudio) {
                playAudio(media);
            } else {
                playVideo(media);
            }
        };

        if (tabEl.classList.contains('active')) {
            // Já está na aba — toca direto.
            if (isAudio) playAudio(media); else playVideo(media);
        } else {
            tabEl.addEventListener('shown.bs.tab', onShown, { once: true });
            bootstrap.Tab.getOrCreateInstance(tabEl).show();
        }
    }

    // --- Transcription search ---
    let transcriptionSearchTimeout;
    let transcriptionSearchAbort = null;  // { term, controller } da busca em voo

    function abortTranscriptionContentSearch() {
        if (transcriptionSearchAbort) {
            transcriptionSearchAbort.controller.abort();
            transcriptionSearchAbort = null;
        }
    }

    // Busca por conteúdo vai ao servidor só quando o termo muda; trocar filtros
    // reaproveita o resultado (ou espera o que já está em voo).
    function applyTranscriptionSearch(options) {
        const term = lastTranscriptionSearchTerm.trim();
        if (transcriptionSearchMode === 'content' && term.length >= 2) {
            const current = transcriptionContentResult;
            if (current?.term !== term || current.stale) runTranscriptionContentSearch(term);
        } else {
            abortTranscriptionContentSearch();
        }
        refreshTranscriptionView(options);
    }

    function runTranscriptionContentSearch(term) {
        abortTranscriptionContentSearch();
        const search = { term, controller: new AbortController() };
        transcriptionSearchAbort = search;
        // Só a busca mais recente pode publicar resultado; os filtros são lidos
        // na hora de desenhar, então valem os que estiverem ativos na chegada.
        const isStale = () => transcriptionSearchAbort !== search;
        const publish = (rows) => {
            transcriptionSearchAbort = null;
            const snippets = new Map();
            rows.forEach(r => {
                if (!r || !r.file_id || !r.media_type) return;
                // Chave (file_id, media_type): áudio e vídeo podem ter o mesmo id.
                snippets.set(`${r.file_id}|${r.media_type}`, { snippet: r.snippet, match_count: r.match_count });
            });
            const isRefresh = transcriptionContentResult?.term === term;
            transcriptionContentResult = { term, snippets };
            refreshTranscriptionView({ rebuildRows: true, keepScroll: isRefresh });
        };
        fetch(`${API_BASE_URL}/transcription/search?q=${encodeURIComponent(term)}`, {
            headers: getAuthHeaders(),
            signal: search.controller.signal
        })
            .then(r => {
                if (!r.ok) throw new Error(`HTTP ${r.status}`);
                return r.json();
            })
            .then(data => {
                if (isStale()) return;
                const rows = Array.isArray(data?.results) ? data.results : [];
                publish(rows);
                if (data?.truncated) {
                    showToast(
                        `Mostrando os primeiros ${rows.length} de ${data.total_matches} resultados`,
                        'info'
                    );
                }
            })
            .catch(err => {
                if (err.name === 'AbortError' || isStale()) return;
                console.error('Erro na busca de conteúdo:', err);
                showToast('Erro na busca de conteúdo das transcrições', 'error');
                publish([]);
            });
    }

    $('#searchTranscriptionInput').on('input', function() {
        clearTimeout(transcriptionSearchTimeout);
        abortTranscriptionContentSearch();
        const term = $(this).val();
        syncClearButton(this);
        const delay = transcriptionSearchMode === 'content' ? 400 : 200;
        transcriptionSearchTimeout = setTimeout(() => {
            lastTranscriptionSearchTerm = term;
            applyTranscriptionSearch();
        }, delay);
    });

    $('input[name="searchTranscriptionMode"]').on('change', function() {
        clearTimeout(transcriptionSearchTimeout);
        lastTranscriptionSearchTerm = $('#searchTranscriptionInput').val();
        transcriptionSearchMode = $(this).val();
        applyTranscriptionSearch({ rebuildRows: true });
    });

    $('input[name="transcribedFilter"]').on('change', function() {
        transcribedFilter = $(this).val();
        refreshTranscriptionView();
    });
    $('input[name="transcriptionTypeFilter"]').on('change', function() {
        transcriptionTypeFilter = $(this).val();
        refreshTranscriptionView();
    });
    $('#transcriptionCategoryFilter').on('change', function() {
        transcriptionCategoryFilter = $(this).val() || '';
        refreshTranscriptionView();
    });

    // Botões de limpar (×) compartilhados nos inputs de busca
    $(document).on('click', '.yd-search-clear', function() {
        const target = $(this).data('target');
        $(target).val('').trigger('input').focus();
    });

    // ESC dentro de um input de busca limpa o conteúdo
    $('.yd-search-input').on('keydown', function(e) {
        if (e.key === 'Escape' && $(this).val()) {
            e.preventDefault();
            $(this).val('').trigger('input');
        }
    });

    // Atalho global '/' para focar a busca da aba ativa
    $(document).on('keydown', function(e) {
        if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return;
        const tag = (e.target.tagName || '').toLowerCase();
        if (tag === 'input' || tag === 'textarea' || tag === 'select' || e.target.isContentEditable) return;
        const activePane = $('.tab-pane.active');
        // Prefer the search field that is actually visible (library vs album detail).
        let $input = activePane.find('.yd-search-input:visible').first();
        if (!$input.length) {
            $input = activePane.find('.yd-search-input').first();
        }
        if ($input.length) {
            e.preventDefault();
            $input.trigger('focus').select();
        }
    });

    // Tab change events
    $('#mainTabs button[data-bs-toggle="pill"]').on('shown.bs.tab', function(e) {
        const target = $(e.target).attr('data-bs-target');
        syncPlayerBarVisibility(target);
        // Sair da aba de transcrições para o poller global (Bootstrap pills
        // apenas ocultam o pane; sem isto o timer continuaria disparando).
        if (target !== '#transcription-pane') {
            stopTranscriptionStatusPoller();
        }
        if (target !== '#download-pane') {
            loadCategoryData();  // resumos de categorias por coleção/álbum/pasta/trilha
        }
        if (target === '#audio-pane') {
            loadAudioList();
        } else if (target === '#video-pane') {
            loadVideoList().then(() => {
                if (pendingCollectionPlay) {
                    const pending = pendingCollectionPlay;
                    pendingCollectionPlay = null;
                    openCollectionById(pending.folderId, {
                        mount: 'videos',
                        playVideoId: pending.videoId,
                        autoplay: pending.autoplay,
                    });
                }
            });
        } else if (target === '#transcription-pane') {
            loadTranscriptionMediaList();
        } else if (target === '#folders-pane') {
            loadFolders(currentFolderId);
        } else if (target === '#albums-pane') {
            loadAlbums();
        } else if (target === '#trails-pane') {
            loadTrails();
            if (currentTrail) reloadCurrentTrail();
        }
    });

    // Album player controls
    $('#refreshAlbumsBtn').on('click', () => {
        loadAlbums();
        showToast('Lista de álbuns atualizada', 'info');
    });
    $('#albumBackBtn').on('click', showAlbumsLibrary);
    $('#albumPlayAllBtn').on('click', () => playAlbumAll());
    $('#albumRemoveErrorsBtn').on('click', () => confirmRemoveAlbumErrors());
    $('#albumRefreshArtistsBtn').on('click', async () => {
        if (!currentAlbum || !currentAlbum.id) return;
        const result = await refreshAlbumArtists(currentAlbum.id);
        if (!result) return;
        try {
            const album = await $.ajax({
                url: `${API_BASE_URL}/albums/${currentAlbum.id}`,
                method: 'GET',
                headers: getAuthHeaders()
            });
            currentAlbum = album;
            renderAlbumDetail(album);
        } catch (e) {
            console.error('reload album after refresh-artists:', e);
        }
    });
    $('#albumPlayPauseBtn').on('click', toggleAlbumPlayPause);
    $('#albumPrevBtn').on('click', playAlbumPrev);
    $('#albumNextBtn').on('click', playAlbumNext);
    $('#albumShuffleBtn').on('click', () => {
        albumShuffle = !albumShuffle;
        $('#albumShuffleBtn').toggleClass('is-active', albumShuffle);
        $('#albumShuffleBtn').attr(
            'title',
            albumShuffle ? 'Aleatório: ligado' : 'Aleatório: desligado'
        );
        // Rebuild queue immediately so Next/Prev respect the new mode.
        rebuildAlbumQueueForShuffleToggle();
    });
    $('#albumRepeatBtn').on('click', cycleAlbumRepeat);
    $('#albumSeekBar').on('input', function() {
        albumSeeking = true;
        const audio = document.getElementById('albumAudioPlayer');
        if (audio && audio.duration) {
            $('#albumCurrentTime').text(formatAlbumTime((this.value / 100) * audio.duration));
        }
    });
    $('#albumSeekBar').on('change', function() {
        const audio = document.getElementById('albumAudioPlayer');
        if (audio && audio.duration) {
            audio.currentTime = (this.value / 100) * audio.duration;
        }
        albumSeeking = false;
    });

    $('#albumVolumeBar').on('input', function() {
        setAlbumVolume(this.value);
    });
    $('#albumMuteBtn').on('click', toggleAlbumMute);
    $('#albumSpeedSelect').on('change', function() {
        setPlayerSpeed(this.value);
    });

    const albumAudioEl = document.getElementById('albumAudioPlayer');
    if (albumAudioEl) {
        albumAudioEl.addEventListener('timeupdate', onAlbumTimeUpdate);
        albumAudioEl.addEventListener('loadedmetadata', onAlbumTimeUpdate);
        albumAudioEl.addEventListener('play', () => setAlbumPlayIcon(true));
        albumAudioEl.addEventListener('pause', () => setAlbumPlayIcon(false));
        albumAudioEl.addEventListener('ended', onAlbumEnded);
        installStreamRecovery(albumAudioEl, {
            currentKey: () => (queueIndex >= 0 && albumQueue[queueIndex] ? albumQueue[queueIndex].id : null),
            restore: (resumeAt) => {
                const track = albumQueue[queueIndex];
                albumAudioEl.src = audioStreamUrl(track);
                applyPlayerSpeed();
                if (resumeAt > 0) {
                    albumAudioEl.addEventListener('loadedmetadata', () => {
                        albumAudioEl.currentTime = resumeAt;
                    }, { once: true });
                }
                albumAudioEl.play().catch(() => {});
            },
            giveUp: () => showToast('Erro ao carregar faixa', 'error'),
        });
    }
    const videoPlayerEl = document.getElementById('videoPlayer');
    if (videoPlayerEl) {
        videoPlayerEl.addEventListener('timeupdate', () => videoPlayTracker.tick(videoPlayerEl));
    }
    if (videoPlayerEl) {
        videoPlayerEl.addEventListener('loadedmetadata', () => {
            const seekTo = pendingVideoSeek;
            pendingVideoSeek = 0;
            if (seekTo > 0 && Number.isFinite(videoPlayerEl.duration) && seekTo < videoPlayerEl.duration) {
                videoPlayerEl.currentTime = seekTo;
                lastProgressSavedAt = seekTo;
                if (announceVideoResume) {
                    showToast(`Retomando de ${formatDuration(seekTo)}`, 'info');
                }
            }
            announceVideoResume = false;
        });
        videoPlayerEl.addEventListener('loadeddata', hideVideoLoading);
        videoPlayerEl.addEventListener('ended', () => {
            saveCurrentVideoProgress(videoPlayerEl, { ended: true });
            scheduleNextEpisode();
        });
        installStreamRecovery(videoPlayerEl, {
            currentKey: () => (currentVideo ? currentVideo.id : null),
            restore: (resumeAt) => {
                if (resumeAt > 0) pendingVideoSeek = resumeAt;
                announceVideoResume = false;
                videoPlayerEl.src = videoStreamUrl(currentVideo);
                videoPlayerEl.play().catch(() => {});
            },
            giveUp: () => {
                hideVideoLoading();
                showToast('Erro ao carregar vídeo', 'error');
            },
        });
        videoPlayerEl.addEventListener('timeupdate', () => onVideoProgressTick(videoPlayerEl));
        videoPlayerEl.addEventListener('pause', () => {
            if (!videoPlayerEl.ended) saveCurrentVideoProgress(videoPlayerEl);
        });
        videoPlayerEl.addEventListener('play', cancelNextEpisode);
    }
    // Fechar/recarregar a página no meio da aula não perde a posição.
    window.addEventListener('pagehide', () => {
        if (videoPlayerEl && currentVideo && !videoPlayerEl.ended) {
            saveCurrentVideoProgress(videoPlayerEl);
        }
    });
    $('#nextEpisodeCancelBtn').on('click', cancelNextEpisode);
    $('#prevEpisodeBtn').on('click', () => {
        const prev = adjacentEpisode(-1);
        if (prev) playVideo(prev);
    });
    $('#nextEpisodeBtn').on('click', () => {
        const next = adjacentEpisode(1);
        if (next) playVideo(next);
    });

    // Um player por vez: dar play em um pausa o outro.
    if (videoPlayerEl && albumAudioEl) {
        videoPlayerEl.addEventListener('play', () => {
            if (!albumAudioEl.paused) albumAudioEl.pause();
        });
        albumAudioEl.addEventListener('play', () => {
            if (!videoPlayerEl.paused) videoPlayerEl.pause();
        });
    }
    loadAlbumVolume();
    loadPlayerSpeed();

    // Folder buttons
    $('#createFolderBtn').on('click', openCreateFolderModal);
    $('#backToParentBtn').on('click', navigateBack);
    $('#refreshFoldersBtn').on('click', () => {
        loadFolders(currentFolderId);
        showToast('Lista de pastas atualizada', 'info');
    });
    $('#saveFolderBtn').on('click', saveFolder);
    $('#moveSelectedBtn').on('click', openBatchMoveModal);
    $('#clearSelectionBtn').on('click', clearSelection);

    // Transcription buttons
    $('#refreshTranscriptionListBtn').on('click', () => {
        loadTranscriptionMediaList();
        showToast('Lista de mídias atualizada', 'info');
    });

    $('#copyTranscriptionBtn').on('click', copyTranscription);
    $('#downloadTranscriptionBtn').on('click', downloadTranscription);
    $('#deleteTranscriptionBtn').on('click', () => {
        if (currentTranscriptionId) {
            const media = currentTranscriptionMedia.find(m => isCurrentTranscription(m.id, m.mediaType));
            confirmDeleteTranscription(
                currentTranscriptionId,
                $('#currentTranscriptionTitle').text(),
                media?.transcription_status,
                currentTranscriptionType
            );
        }
    });
    $('#modalCopyTranscriptionBtn').on('click', copyTranscription);
    $('#modalDownloadTranscriptionBtn').on('click', downloadTranscription);

    // Prevent video right-click
    $('#videoPlayer').on('contextmenu', (e) => e.preventDefault());

    // Enter key on URL inputs
    $('#audioUrl').on('keypress', function(e) {
        if (e.which === 13) downloadAudio();
    });

    $('#videoUrl').on('keypress', function(e) {
        if (e.which === 13) downloadVideo();
    });

    // ========================================
    // Initialize
    // ========================================
    initTheme();
    authenticate();
});
