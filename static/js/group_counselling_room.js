(() => {
    const config = document.getElementById('groupMeeting');
    const videoGrid = document.getElementById('videoGrid');
    const joinButton = document.getElementById('joinSessionBtn');
    const displayNameForm = document.getElementById('displayNameForm');
    const displayNameInput = document.getElementById('preferredDisplayName');
    const confirmNameJoinButton = document.getElementById('confirmNameJoinBtn');
    const cancelNamePromptButton = document.getElementById('cancelNamePromptBtn');
    const admitAllButton = document.getElementById('admitAllButton');
    const micButton = document.getElementById('micButton');
    const cameraButton = document.getElementById('cameraButton');
    const screenButton = document.getElementById('screenButton');
    const handButton = document.getElementById('handButton');
    const leaveButton = document.getElementById('leaveButton');
    const panelToggleButton = document.getElementById('panelToggleButton');
    const participantOverflow = document.getElementById('participantOverflow');
    const chatForm = document.getElementById('chatForm');
    const chatInput = document.getElementById('chatInput');
    const sendChatButton = document.getElementById('sendChatButton');
    const csrfToken = document.querySelector('#csrfForm [name=csrfmiddlewaretoken]')?.value || '';
    const isConfigured = config.dataset.livekitConfigured === 'true';
    const roomState = config.dataset.roomState;
    const role = config.dataset.role;
    const isAnonymous = config.dataset.anonymous === 'true';
    let admitted = config.dataset.admitted === 'true';
    const raisedHands = new Set();
    const activeSpeakers = new Set();
    const MAX_VISIBLE_VIDEO_TILES = 10;
    const sdk = window.LivekitClient;
    let room = null;
    let micEnabled = false;
    let cameraEnabled = false;
    let handRaised = false;
    let sessionTimer = null;

    const setStatus = (text, state = '') => {
        document.getElementById('connectionStatus').textContent = text;
        const dot = document.getElementById('connectionDot');
        dot.classList.toggle('connected', state === 'connected');
        dot.classList.toggle('problem', state === 'problem');
    };

    const showError = (text) => {
        const banner = document.getElementById('roomError');
        banner.textContent = text;
        banner.classList.add('visible');
    };

    function renderWaitingParticipants(participants) {
        const container = document.getElementById('waitingParticipants');
        if (!container) return;
        container.replaceChildren();
        if (admitAllButton) admitAllButton.hidden = participants.length === 0;
        if (!participants.length) {
            const empty = document.createElement('span');
            empty.className = 'roster-role';
            empty.textContent = 'No participants waiting.';
            container.appendChild(empty);
            return;
        }
        participants.forEach(participant => {
            const row = document.createElement('div');
            row.className = 'waiting-person';
            const details = document.createElement('div');
            const name = document.createElement('strong');
            name.textContent = participant.name;
            const status = document.createElement('span');
            status.textContent = participant.has_opened_room ? 'In the waiting room' : 'Registered';
            details.append(name, document.createElement('br'), status);
            row.append(details);
            container.appendChild(row);
        });
    }

    async function refreshRoomState() {
        try {
            const response = await fetch(config.dataset.roomStateUrl, {
                credentials: 'same-origin',
                cache: 'no-store',
                headers: { Accept: 'application/json' },
            });
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || 'Room status could not be refreshed.');
            if (data.room_state === 'ended' && !room) {
                if (joinButton) {
                    joinButton.disabled = true;
                    joinButton.textContent = 'Session ended';
                }
                const title = document.getElementById('roomMessageTitle');
                const text = document.getElementById('roomMessageText');
                if (title) title.textContent = 'Session ended';
                if (text) text.textContent = 'This group room is now closed.';
                setStatus('Session ended');
                return;
            }
            if (role === 'facilitator') {
                renderWaitingParticipants(data.waiting_participants || []);
            } else {
                const wasAdmitted = admitted;
                admitted = Boolean(data.admitted);
                if (roomState === 'live' && joinButton && !room) {
                    joinButton.disabled = !admitted || !isConfigured;
                    joinButton.textContent = admitted ? 'Join group session' : 'Waiting for admission';
                    const title = document.getElementById('roomMessageTitle');
                    const text = document.getElementById('roomMessageText');
                    if (admitted && title) title.textContent = 'You can join the group session';
                    if (admitted && text) text.textContent = 'Your facilitator has admitted you. Join when you are ready.';
                    if (!wasAdmitted && admitted) setStatus('You have been admitted');
                }
            }
        } catch (error) {
            console.warn('Group room status could not be refreshed.', error);
        }
    }

    async function submitAdmission(payload) {
        const response = await fetch(config.dataset.admitUrl, {
            method: 'POST',
            credentials: 'same-origin',
            cache: 'no-store',
            headers: {
                'X-CSRFToken': csrfToken,
                'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
                Accept: 'application/json',
            },
            body: new URLSearchParams(payload),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Participants could not be admitted.');
        return data;
    }

    async function admitAllParticipants() {
        if (!admitAllButton || admitAllButton.disabled) return;
        admitAllButton.disabled = true;
        clearError();
        try {
            await submitAdmission({ admit_all: '1' });
            await refreshRoomState();
        } catch (error) {
            showError(error.message || 'Participants could not be admitted.');
        } finally {
            admitAllButton.disabled = false;
        }
    }

    const clearError = () => {
        const banner = document.getElementById('roomError');
        banner.textContent = '';
        banner.classList.remove('visible');
    };

    function findTile(identity, source = 'camera') {
        return [...videoGrid.querySelectorAll('.video-tile[data-identity]')]
            .find(tile => tile.dataset.identity === identity && tile.dataset.source === source);
    }

    function ensureTile(participant, source = 'camera') {
        if (participant === room?.localParticipant && source === 'camera') return null;
        let tile = findTile(participant.identity, source);
        if (tile) return tile;

        tile = document.createElement('article');
        tile.className = `video-tile${source === 'screen' ? ' screen-share' : ''}`;
        tile.dataset.identity = participant.identity;
        tile.dataset.source = source;

        const placeholder = document.createElement('div');
        placeholder.className = 'video-placeholder';
        const avatar = document.createElement('span');
        avatar.className = 'avatar';
        avatar.textContent = (participant.name || 'P').trim().slice(0, 1).toUpperCase();
        placeholder.append(avatar);

        const name = document.createElement('span');
        name.className = 'participant-label';
        name.textContent = `${participant.name || 'Participant'}${source === 'screen' ? ' · sharing screen' : ''}`;

        const mic = document.createElement('span');
        mic.className = 'mic-state';
        mic.textContent = participant.isMicrophoneEnabled ? '🎙' : '🔇';
        mic.setAttribute('aria-label', participant.isMicrophoneEnabled ? 'Microphone on' : 'Microphone muted');

        const speaker = document.createElement('span');
        speaker.className = 'speaker-indicator';
        speaker.innerHTML = '<span class="speaking-dots" aria-hidden="true"><i></i><i></i><i></i></span> Speaking';

        tile.append(placeholder, name, mic, speaker);
        videoGrid.appendChild(tile);
        updateTileVisibility();
        return tile;
    }

    function updateMicIndicators(participant) {
        const microphoneOn = participant.isMicrophoneEnabled;
        [findTile(participant.identity, 'camera'), findTile(participant.identity, 'screen')]
            .filter(Boolean)
            .forEach(tile => {
                const mic = tile.querySelector('.mic-state');
                if (!mic) return;
                mic.textContent = microphoneOn ? '🎙' : '🔇';
                mic.setAttribute('aria-label', microphoneOn ? 'Microphone on' : 'Microphone muted');
            });
    }

    function attachTrack(track, participant, publication) {
        const source = publication?.source === sdk.Track.Source.ScreenShare
            || track.source === sdk.Track.Source.ScreenShare
            ? 'screen'
            : 'camera';
        if (track.kind === sdk.Track.Kind.Audio && participant === room.localParticipant) return;
        const tile = ensureTile(participant, source);
        if (track.kind === sdk.Track.Kind.Audio) {
            const element = track.attach();
            element.autoplay = true;
            document.getElementById('audioContainer').appendChild(element);
            return;
        }
        if (track.kind !== sdk.Track.Kind.Video) return;

        if (!tile) return;
        const element = track.attach();
        element.autoplay = true;
        element.playsInline = true;
        element.className = participant === room.localParticipant && source === 'camera' ? 'local-video' : '';
        if (source === 'screen') element.dataset.source = 'screen-share';
        const placeholder = tile.querySelector('.video-placeholder');
        if (placeholder) placeholder.hidden = true;
        tile.insertBefore(element, tile.firstChild);
        updateTileVisibility();
    }

    function removeTrack(track, publication, participant) {
        track.detach().forEach(element => element.remove());
        const source = publication?.source === sdk.Track.Source.ScreenShare
            || track.source === sdk.Track.Source.ScreenShare
            ? 'screen'
            : 'camera';
        const tile = findTile(participant.identity, source);
        if (source === 'screen') {
            tile?.remove();
        } else {
            const placeholder = tile?.querySelector('.video-placeholder');
            if (placeholder) placeholder.hidden = false;
        }
        updateTileVisibility();
    }

    function updateTileVisibility() {
        const tiles = [...videoGrid.querySelectorAll('.video-tile[data-identity]')];
        tiles.sort((left, right) => {
            const leftSpeaking = activeSpeakers.has(left.dataset.identity) ? 1 : 0;
            const rightSpeaking = activeSpeakers.has(right.dataset.identity) ? 1 : 0;
            return rightSpeaking - leftSpeaking;
        });
        tiles.forEach((tile, index) => {
            tile.classList.toggle('is-speaking', activeSpeakers.has(tile.dataset.identity));
            tile.hidden = index >= MAX_VISIBLE_VIDEO_TILES;
            videoGrid.insertBefore(tile, participantOverflow);
        });
        if (participantOverflow) {
            const hiddenCount = Math.max(0, tiles.length - MAX_VISIBLE_VIDEO_TILES);
            participantOverflow.hidden = hiddenCount === 0;
            participantOverflow.textContent = hiddenCount
                ? `+ ${hiddenCount} more video feed${hiddenCount === 1 ? '' : 's'} — open Participants to view everyone`
                : '';
        }
    }

    function showParticipants() {
        document.getElementById('tab-people')?.click();
        document.getElementById('groupMeeting').classList.add('chat-open');
        if (panelToggleButton) {
            panelToggleButton.setAttribute('aria-expanded', 'true');
            panelToggleButton.querySelector('span').textContent = 'Close panel';
        }
    }

    function updateParticipantCount() {
        if (!room) return;
        document.getElementById('participantCount').textContent =
            String(room.remoteParticipants.size + 1);
    }

    function updateRoster() {
        const list = document.getElementById('participantList');
        if (!room) return;
        list.replaceChildren();
        const participants = [room.localParticipant, ...room.remoteParticipants.values()];
        for (const participant of participants) {
            const row = document.createElement('div');
            row.className = 'roster-person';
            const avatar = document.createElement('span');
            avatar.className = 'roster-avatar';
            avatar.textContent = (participant.name || 'P').trim().slice(0, 1).toUpperCase();
            const name = document.createElement('span');
            name.className = 'roster-name';
            name.textContent = participant.name || 'Participant';
            const role = document.createElement('span');
            role.className = 'roster-role';
            role.textContent = participant.identity === room.localParticipant.identity
                ? 'You'
                : raisedHands.has(participant.identity) ? '✋ Hand raised' : 'In session';
            row.append(avatar, name, role);
            list.appendChild(row);
        }
        updateParticipantCount();
    }

    function addChatMessage(sender, text, mine = false) {
        const messages = document.getElementById('chatMessages');
        document.getElementById('chatEmpty')?.remove();
        const article = document.createElement('article');
        article.className = `chat-message${mine ? ' mine' : ''}`;
        const header = document.createElement('div');
        header.className = 'chat-message-head';
        const name = document.createElement('span');
        name.textContent = sender;
        const time = document.createElement('time');
        time.textContent = new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
        const body = document.createElement('div');
        body.className = 'chat-message-body';
        body.textContent = text;
        header.append(name, time);
        article.append(header, body);
        messages.appendChild(article);
        messages.scrollTop = messages.scrollHeight;
    }

    function handleData(payload, participant) {
        try {
            const message = JSON.parse(new TextDecoder().decode(payload));
            if (message.type === 'chat' && typeof message.text === 'string') {
                addChatMessage(participant?.name || 'Participant', message.text);
            } else if (message.type === 'hand' && participant) {
                if (message.raised) raisedHands.add(participant.identity);
                else raisedHands.delete(participant.identity);
                updateRoster();
            }
        } catch (error) {
            console.warn('An invalid live-session data message was ignored.', error);
        }
    }

    function setupRoomEvents() {
        room.on(sdk.RoomEvent.TrackSubscribed, (track, publication, participant) => {
            attachTrack(track, participant, publication);
            updateRoster();
        });
        room.on(sdk.RoomEvent.TrackUnsubscribed, (track, publication, participant) => removeTrack(track, publication, participant));
        room.on(sdk.RoomEvent.TrackMuted, (publication, participant) => updateMicIndicators(participant));
        room.on(sdk.RoomEvent.TrackUnmuted, (publication, participant) => updateMicIndicators(participant));
        room.on(sdk.RoomEvent.ParticipantConnected, participant => {
            ensureTile(participant);
            updateRoster();
        });
        room.on(sdk.RoomEvent.ParticipantDisconnected, participant => {
            [...videoGrid.querySelectorAll('.video-tile[data-identity]')]
                .filter(tile => tile.dataset.identity === participant.identity)
                .forEach(tile => tile.remove());
            raisedHands.delete(participant.identity);
            activeSpeakers.delete(participant.identity);
            updateRoster();
            updateTileVisibility();
        });
        room.on(sdk.RoomEvent.LocalTrackPublished, publication => {
            if (publication.track) attachTrack(publication.track, room.localParticipant, publication);
        });
        room.on(sdk.RoomEvent.ActiveSpeakersChanged, participants => {
            activeSpeakers.clear();
            participants.forEach(participant => activeSpeakers.add(participant.identity));
            updateTileVisibility();
        });
        room.on(sdk.RoomEvent.DataReceived, (payload, participant) => handleData(payload, participant));
        room.on(sdk.RoomEvent.Reconnecting, () => setStatus('Reconnecting…', 'problem'));
        room.on(sdk.RoomEvent.Reconnected, () => setStatus('Connected', 'connected'));
        room.on(sdk.RoomEvent.Disconnected, () => setStatus('Disconnected', 'problem'));
        room.on(sdk.RoomEvent.ConnectionStateChanged, state => {
            if (state === sdk.ConnectionState.Connected) setStatus('Connected', 'connected');
            else if (state === sdk.ConnectionState.Reconnecting) setStatus('Reconnecting…', 'problem');
        });
    }

    async function joinSession(preferredName = '') {
        if (!isConfigured || roomState !== 'live' || (role === 'participant' && !admitted)) return;
        if (!sdk?.Room) {
            showError('The video service could not load. Refresh the page or contact support.');
            return;
        }
        const joinControl = role === 'participant' && !isAnonymous ? confirmNameJoinButton : joinButton;
        clearError();
        joinControl.disabled = true;
        joinControl.textContent = 'Connecting…';
        setStatus('Authorizing…');

        try {
            const formBody = new URLSearchParams();
            if (role === 'participant' && !isAnonymous) {
                formBody.set('preferred_name', preferredName);
            }
            const response = await fetch(config.dataset.tokenUrl, {
                method: 'POST',
                credentials: 'same-origin',
                cache: 'no-store',
                headers: {
                    'X-CSRFToken': csrfToken,
                    'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
                    Accept: 'application/json',
                },
                body: formBody,
            });
            const credentials = await response.json();
            if (!response.ok) throw new Error(credentials.error || 'You could not be authorized to join.');
            config.dataset.participantName = credentials.participant_name;

            room = new sdk.Room({ adaptiveStream: true, dynacast: true });
            setupRoomEvents();
            await room.connect(credentials.server_url, credentials.token);

            const message = document.getElementById('roomMessage');
            if (message) message.remove();
            ensureTile(room.localParticipant);
            for (const participant of room.remoteParticipants.values()) {
                ensureTile(participant);
                for (const publication of participant.trackPublications.values()) {
                    if (publication.track) attachTrack(publication.track, participant, publication);
                }
            }
            updateRoster();

            const mediaIssues = [];
            try {
                await room.localParticipant.setMicrophoneEnabled(true);
                micEnabled = true;
            } catch (error) {
                mediaIssues.push('microphone');
            }
            try {
                await room.localParticipant.setCameraEnabled(true);
                cameraEnabled = true;
            } catch (error) {
                mediaIssues.push('camera');
            }
            updateControlState();
            setStatus('Connected', 'connected');
            joinButton.hidden = true;
            enableCallControls(true);
            if (mediaIssues.length) {
                showError(`Your ${mediaIssues.join(' and ')} could not be enabled. Check browser permissions or use the controls to retry.`);
            }
            startSessionTimer();
        } catch (error) {
            setStatus('Could not connect', 'problem');
            showError(error.message || 'Could not join this session. Please try again.');
            if (room) {
                await room.disconnect();
                room = null;
            }
            joinControl.disabled = false;
            joinControl.textContent = 'Try joining again';
        }
    }

    function enableCallControls(enabled) {
        [micButton, cameraButton, screenButton, handButton, leaveButton, chatInput, sendChatButton]
            .forEach(control => { control.disabled = !enabled; });
    }

    function updateControlState() {
        micButton.setAttribute('aria-pressed', String(!micEnabled));
        micButton.title = micEnabled ? 'Mute microphone' : 'Turn microphone on';
        micButton.setAttribute('aria-label', micButton.title);
        micButton.innerHTML = micEnabled
            ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6"/></svg>'
            : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m3 3 18 18"/><rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 12 5M19 11a7 7 0 0 1-1 3M12 18v3M9 21h6"/></svg>';
        cameraButton.setAttribute('aria-pressed', String(!cameraEnabled));
        cameraButton.title = cameraEnabled ? 'Turn camera off' : 'Turn camera on';
        cameraButton.setAttribute('aria-label', cameraButton.title);
        cameraButton.innerHTML = cameraEnabled
            ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="6" width="14" height="12" rx="2"/><path d="m22 8-6 4 6 4z"/></svg>'
            : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m3 3 18 18"/><rect x="2" y="6" width="14" height="12" rx="2"/><path d="m22 8-6 4 6 4z"/></svg>';
        handButton.setAttribute('aria-pressed', String(handRaised));
        handButton.textContent = handRaised ? '✋ Lower hand' : '✋ Raise hand';
        screenButton.innerHTML = room?.localParticipant.isScreenShareEnabled
            ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="13" rx="2"/><path d="M12 17v4M8 21h8M9 10l3 3 3-3"/></svg> Stop sharing'
            : '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="13" rx="2"/><path d="M12 17v4M8 21h8M12 13V8m-2 2 2-2 2 2"/></svg> Share screen';
    }

    async function toggleMicrophone() {
        if (!room) return;
        try {
            micEnabled = !micEnabled;
            await room.localParticipant.setMicrophoneEnabled(micEnabled);
            updateControlState();
            const localTile = findTile(room.localParticipant.identity);
            const micState = localTile?.querySelector('.mic-state');
            if (micState) micState.textContent = micEnabled ? '🎙' : '🔇';
            clearError();
        } catch (error) {
            micEnabled = !micEnabled;
            updateControlState();
            showError('Could not change your microphone setting. Check browser permissions.');
        }
    }

    async function toggleCamera() {
        if (!room) return;
        try {
            cameraEnabled = !cameraEnabled;
            await room.localParticipant.setCameraEnabled(cameraEnabled);
            updateControlState();
            clearError();
        } catch (error) {
            cameraEnabled = !cameraEnabled;
            updateControlState();
            showError('Could not change your camera setting. Check browser permissions.');
        }
    }

    async function toggleScreenShare() {
        if (!room) return;
        try {
            const share = !room.localParticipant.isScreenShareEnabled;
            await room.localParticipant.setScreenShareEnabled(share);
            updateControlState();
            clearError();
        } catch (error) {
            showError('Screen sharing is unavailable or permission was not granted.');
        }
    }

    async function toggleHand() {
        if (!room) return;
        handRaised = !handRaised;
        if (handRaised) raisedHands.add(room.localParticipant.identity);
        else raisedHands.delete(room.localParticipant.identity);
        updateControlState();
        updateRoster();
        try {
            await room.localParticipant.publishData(
                new TextEncoder().encode(JSON.stringify({ type: 'hand', raised: handRaised })),
                { reliable: true, topic: 'group-room-events' },
            );
        } catch (error) {
            showError('Your hand-raise status could not be shared. Try again.');
        }
    }

    async function leaveSession() {
        if (room) {
            await room.disconnect();
            room = null;
        }
        window.location.assign(config.dataset.returnUrl);
    }

    function startSessionTimer() {
        let remaining = Number(config.dataset.secondsUntilEnd);
        const timer = document.getElementById('sessionTimer');
        const render = () => {
            if (remaining <= 0) {
                timer.textContent = 'Session time ended';
                window.clearInterval(sessionTimer);
                leaveSession();
                return;
            }
            const hours = Math.floor(remaining / 3600);
            const minutes = Math.floor((remaining % 3600) / 60);
            const seconds = remaining % 60;
            timer.textContent = `${hours ? `${hours}:` : ''}${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')} left`;
            remaining -= 1;
        };
        render();
        sessionTimer = window.setInterval(render, 1000);
    }

    document.querySelectorAll('.tab').forEach(tab => {
        tab.addEventListener('click', () => {
            document.querySelectorAll('.tab').forEach(item => item.setAttribute('aria-selected', String(item === tab)));
            document.querySelectorAll('.tab-panel').forEach(panel => panel.classList.toggle('active', panel.id === tab.getAttribute('aria-controls')));
        });
    });

    chatForm.addEventListener('submit', async event => {
        event.preventDefault();
        const text = chatInput.value.trim();
        if (!room || !text) return;
        try {
            await room.localParticipant.publishData(
                new TextEncoder().encode(JSON.stringify({ type: 'chat', text })),
                { reliable: true, topic: 'group-chat' },
            );
            addChatMessage(config.dataset.participantName || 'You', text, true);
            chatInput.value = '';
            chatInput.focus();
            clearError();
        } catch (error) {
            showError('Your message could not be sent. Please try again.');
        }
    });

    joinButton?.addEventListener('click', () => {
        if (role === 'participant' && !isAnonymous && displayNameForm) {
            joinButton.hidden = true;
            displayNameForm.hidden = false;
            displayNameInput.focus();
            return;
        }
        joinSession();
    });
    displayNameForm?.addEventListener('submit', event => {
        event.preventDefault();
        if (!displayNameInput.reportValidity()) return;
        joinSession(displayNameInput.value);
    });
    cancelNamePromptButton?.addEventListener('click', () => {
        displayNameForm.hidden = true;
        joinButton.hidden = false;
    });
    admitAllButton?.addEventListener('click', admitAllParticipants);
    micButton.addEventListener('click', toggleMicrophone);
    cameraButton.addEventListener('click', toggleCamera);
    screenButton.addEventListener('click', toggleScreenShare);
    handButton.addEventListener('click', toggleHand);
    leaveButton.addEventListener('click', leaveSession);
    participantOverflow?.addEventListener('click', showParticipants);
    panelToggleButton?.addEventListener('click', () => {
        const meeting = document.getElementById('groupMeeting');
        const open = meeting.classList.toggle('chat-open');
        panelToggleButton.setAttribute('aria-expanded', String(open));
        panelToggleButton.querySelector('span').textContent = open ? 'Close panel' : 'Chat';
    });

    if (roomState === 'upcoming') {
        let seconds = Number(config.dataset.secondsUntilOpen);
        const countdown = document.getElementById('roomCountdown');
        const updateCountdown = () => {
            if (seconds <= 0) {
                window.location.reload();
                return;
            }
            const minutes = Math.floor(seconds / 60);
            const remainder = seconds % 60;
            countdown.textContent = `Room opens in ${minutes}m ${remainder}s`;
            seconds -= 1;
        };
        updateCountdown();
        window.setInterval(updateCountdown, 1000);
    }

    refreshRoomState();
    window.setInterval(refreshRoomState, 5000);

    window.addEventListener('pagehide', () => {
        if (sessionTimer) window.clearInterval(sessionTimer);
        if (room) room.disconnect();
    });
})();
