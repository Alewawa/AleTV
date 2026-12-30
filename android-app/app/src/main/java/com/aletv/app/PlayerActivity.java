package com.aletv.app;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.KeyEvent;
import android.view.View;
import android.view.Window;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.TextView;

import androidx.annotation.Nullable;
import android.os.SystemClock;
import androidx.media3.exoplayer.DefaultLoadControl;
import androidx.media3.common.MimeTypes;
import androidx.media3.exoplayer.mediacodec.MediaCodecSelector;
import androidx.media3.exoplayer.video.VideoFrameMetadataListener;
import java.util.Collections;
import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.datasource.DefaultDataSource;
import androidx.media3.datasource.DefaultHttpDataSource;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.exoplayer.DefaultRenderersFactory;
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory;
import androidx.media3.ui.PlayerView;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.Map;

public final class PlayerActivity extends Activity {
    private PlayerView playerView;
    private ExoPlayer player;
    private View errorPanel;
    private TextView errorText;
    private View channelOverlay;
    private TextView channelTitle;
    private ImageView playerLogo;
    private TextView playerInitials;

    private ArrayList<Channel> channels = new ArrayList<>();
    private int currentIndex = 0;
    private Channel currentChannel;

    private boolean retried;
    private boolean resumePlayback;
    private boolean videoStarted;
    private long lastPosition;
    private long lastProgress;
    private boolean pendingTune;
    private boolean saved;
    private long generation;
    private Player.Listener listener;
    private FrameClock frameClock;
    private static final long TIMEOUT_MS = 10000;
    private static final long STALE_FRAME_MS = 1400;
    private final Runnable tune = () -> {
        pendingTune = false;
        startPlayback();
    };
    private final Runnable watchPlayback = this::checkPlayback;

    // El reproductor escribe en su propio hilo. Cada canal tiene su reloj.
    private static final class FrameClock implements VideoFrameMetadataListener {
        volatile long latest;
        @Override
        public void onVideoFrameAboutToBeRendered(long ptsUs, long releaseNs,
                androidx.media3.common.Format format, android.media.MediaFormat mediaFormat) {
            latest = SystemClock.elapsedRealtime();
        }
    }

    private final Handler handler = new Handler(Looper.getMainLooper());

    private final Runnable hideOverlayRunnable = () -> {
        if (channelOverlay != null) {
            channelOverlay.animate()
                    .alpha(0f)
                    .setDuration(250)
                    .withEndAction(() -> channelOverlay.setVisibility(View.INVISIBLE))
                    .start();
        }
    };

    @Override
    @SuppressWarnings("unchecked")
    protected void onCreate(@Nullable Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        requestWindowFeature(Window.FEATURE_NO_TITLE);
        setContentView(R.layout.activity_player);
        hideSystemUi();

        Object serialized = getIntent().getSerializableExtra("channels");
        if (serialized instanceof ArrayList) {
            channels = (ArrayList<Channel>) serialized;
        }

        currentIndex = getIntent().getIntExtra("position", 0);
        if (currentIndex < 0) currentIndex = 0;
        if (currentIndex >= channels.size()) currentIndex = Math.max(0, channels.size() - 1);

        playerView = findViewById(R.id.playerView);
        errorPanel = findViewById(R.id.errorPanel);
        errorText = findViewById(R.id.playbackErrorText);
        channelOverlay = findViewById(R.id.channelOverlay);
        channelTitle = findViewById(R.id.channelTitle);
        playerLogo = findViewById(R.id.playerLogo);
        playerInitials = findViewById(R.id.playerInitials);

        Button retry = findViewById(R.id.playerRetryButton);
        Button external = findViewById(R.id.openExternalButton);
        Button back = findViewById(R.id.backButton);

        retry.setOnClickListener(v -> {
            retried = false;
            errorPanel.setVisibility(View.GONE);
            startPlayback();
        });

        external.setOnClickListener(v -> openExternalPlayer());
        back.setOnClickListener(v -> finish());

        if (channels.isEmpty()) {
            showError("No se recibio la lista de canales.");
        } else {
            loadCurrentChannel();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (resumePlayback) {
            resumePlayback = false;
            startPlayback();
        }
        hideSystemUi();
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        if (event.getAction() == KeyEvent.ACTION_DOWN && event.getRepeatCount() == 0) {
            int key = event.getKeyCode();

            // Flecha arriba / Channel+ = canal siguiente.
            if (key == KeyEvent.KEYCODE_DPAD_UP || key == KeyEvent.KEYCODE_CHANNEL_UP) {
                switchChannel(+1);
                return true;
            }

            // Flecha abajo / Channel- = canal anterior.
            if (key == KeyEvent.KEYCODE_DPAD_DOWN || key == KeyEvent.KEYCODE_CHANNEL_DOWN) {
                switchChannel(-1);
                return true;
            }
            if ((key == KeyEvent.KEYCODE_DPAD_CENTER || key == KeyEvent.KEYCODE_ENTER)
                    && errorPanel.getVisibility() != View.VISIBLE && currentChannel != null) {
                showChannelOverlay();
                return true;
            }
        }

        return super.dispatchKeyEvent(event);
    }

    private void switchChannel(int delta) {
        if (channels == null || channels.isEmpty()) return;

        // Cortar el sonido en la primera pulsación, antes de actualizar la guía.
        if (!pendingTune) stopCurrent();
        int size = channels.size();
        currentIndex = (currentIndex + delta + size) % size;

        retried = false;
        errorPanel.setVisibility(View.GONE);
        // Actualizar el nombre de inmediato. Si llegan más pulsaciones,
        // abrir únicamente el último canal elegido.
        currentChannel = channels.get(currentIndex);
        updateChannelOverlay();
        pendingTune = true;
        handler.removeCallbacks(tune);
        handler.removeCallbacks(watchPlayback);
        handler.postDelayed(tune, 140);
    }

    private void loadCurrentChannel() {
        if (channels == null || channels.isEmpty()) return;

        currentChannel = channels.get(currentIndex);
        updateChannelOverlay();
        startPlayback();
    }

    private void updateChannelOverlay() {
        if (currentChannel == null) return;

        channelTitle.setText(
                (currentIndex + 1) + "  " + currentChannel.name
        );
        TextView hint = findViewById(R.id.channelHint);
        if (hint != null) {
            hint.setText("↑ siguiente    ↓ anterior    Atrás para ver la guía");
        }

        LogoLoader.load(playerLogo, playerInitials, currentChannel);
        showChannelOverlay();
    }

    private void showChannelOverlay() {
        handler.removeCallbacks(hideOverlayRunnable);
        channelOverlay.animate().cancel();
        channelOverlay.setAlpha(1f);
        channelOverlay.setVisibility(View.VISIBLE);
        handler.postDelayed(hideOverlayRunnable, 4200);
    }

    private void hideSystemUi() {
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
        );
    }

    private void failPlayback() {
        if (pendingTune || isFinishing() || isDestroyed()) return;
        stopCurrent();
        if (!retried) {
            retried = true;
            pendingTune = true;
            handler.postDelayed(tune, 350);
        } else {
            showError("No se pudo reproducir " + currentChannel.name
                    + ".\nPulsa ↑ o ↓ para cambiar de canal.");
        }
    }

    private void checkPlayback() {
        if (pendingTune || player == null || frameClock == null) return;
        long now = SystemClock.elapsedRealtime();
        long position = player.getCurrentPosition();
        boolean recent = videoStarted && now - frameClock.latest < STALE_FRAME_MS;
        boolean audio = player.getCurrentTracks().isTypeSelected(C.TRACK_TYPE_AUDIO);
        // Si la imagen queda detenida, no dejar el sonido avanzando solo.
        if (recent != (player.getVolume() > 0f)) player.setVolume(recent ? 1f : 0f);
        if (!player.getPlayWhenReady()) {
            lastProgress = now;
        } else if (recent && audio && position != lastPosition && player.isPlaying()) {
            lastProgress = now;
            if (!saved) {
                LastChannelStore.save(this, currentChannel);
                saved = true;
            }
        }
        lastPosition = position;
        if (now - lastProgress >= TIMEOUT_MS) {
            failPlayback();
            return;
        }
        handler.postDelayed(watchPlayback, 300);
    }

    private void startPlayback() {
        if (currentChannel == null) return;
        if (currentChannel.url.isEmpty()) {
            showError("Este canal no tiene una URL válida.");
            return;
        }
        videoStarted = false;
        lastPosition = -1;
        saved = false;
        lastProgress = SystemClock.elapsedRealtime();
        final long session = ++generation;

        DefaultHttpDataSource.Factory httpFactory =
                new DefaultHttpDataSource.Factory()
                        .setAllowCrossProtocolRedirects(true)
                        .setConnectTimeoutMs(6500)
                        .setReadTimeoutMs(9500)
                        .setUserAgent(
                                currentChannel.userAgent.isEmpty()
                                        ? "Mozilla/5.0 (Android TV; AleTV/1.7)"
                                        : currentChannel.userAgent
                        );

        Map<String, String> headers = new HashMap<>();
        if (!currentChannel.referer.isEmpty()) {
            headers.put("Referer", currentChannel.referer);
        }
        if (!currentChannel.origin.isEmpty()) {
            headers.put("Origin", currentChannel.origin);
        }
        if (!headers.isEmpty()) {
            httpFactory.setDefaultRequestProperties(headers);
        }

        DefaultDataSource.Factory dataSourceFactory =
                new DefaultDataSource.Factory(this, httpFactory);

        DefaultMediaSourceFactory mediaSourceFactory =
                new DefaultMediaSourceFactory(dataSourceFactory);

        if (player == null) {
            // Un reproductor para todos los canales. El video sigue usando
            // MediaCodec y el audio MPEG Layer II se decodifica con FFmpeg.
            DefaultRenderersFactory renderers = new DefaultRenderersFactory(this)
                    .setEnableDecoderFallback(true)
                    .setExtensionRendererMode(DefaultRenderersFactory.EXTENSION_RENDERER_MODE_ON)
                    .setMediaCodecSelector((mime, secure, tunneling) -> {
                        if (MimeTypes.AUDIO_MPEG_L2.equals(mime) || MimeTypes.AUDIO_MPEG_L1.equals(mime)) {
                            return Collections.emptyList();
                        }
                        return MediaCodecSelector.DEFAULT.getDecoderInfos(mime, secure, tunneling);
                    });
            player = new ExoPlayer.Builder(this, renderers)
                    .setLoadControl(new DefaultLoadControl.Builder()
                            .setBufferDurationsMs(6500, 15000, 1200, 2800)
                            .setTargetBufferBytes(16 * 1024 * 1024)
                            .build())
                    .setReleaseTimeoutMs(600)
                    .build();
            playerView.setPlayer(player);
        }
        player.setVolume(0f);
        frameClock = new FrameClock();
        player.setVideoFrameMetadataListener(frameClock);
        listener = new Player.Listener() {
            @Override
            public void onRenderedFirstFrame() {
                if (session != generation || listener != this || pendingTune) return;
                videoStarted = true;
                frameClock.latest = SystemClock.elapsedRealtime();
                player.setVolume(1f);
            }

            @Override
            public void onPlaybackStateChanged(int state) {
                if (state == Player.STATE_ENDED) {
                    handler.post(() -> { if (session == generation && listener == this && !pendingTune) failPlayback(); });
                }
            }

            @Override
            public void onPlayerError(PlaybackException error) {
                handler.post(() -> { if (session == generation && listener == this && !pendingTune) failPlayback(); });
            }
        };
        player.addListener(listener);
        MediaItem item = new MediaItem.Builder()
                .setUri(currentChannel.url)
                .setMediaId(currentChannel.id + "-" + session)
                .setMimeType(MimeTypes.APPLICATION_M3U8)
                .build();
        player.setMediaSource(mediaSourceFactory.createMediaSource(item));
        player.prepare();
        player.play();
        handler.postDelayed(watchPlayback, 300);
    }

    private void showError(String message) {
        errorText.setText(message);
        errorPanel.setVisibility(View.VISIBLE);
        Button retry = findViewById(R.id.playerRetryButton);
        retry.requestFocus();
    }

    private void openExternalPlayer() {
        if (currentChannel == null || currentChannel.url.isEmpty()) return;

        Uri uri = Uri.parse(currentChannel.url);

        Intent vlc = new Intent(Intent.ACTION_VIEW);
        vlc.setDataAndType(uri, "application/x-mpegURL");
        vlc.setPackage("org.videolan.vlc");
        vlc.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);

        try {
            startActivity(vlc);
            return;
        } catch (ActivityNotFoundException ignored) {
        }

        Intent generic = new Intent(Intent.ACTION_VIEW);
        generic.setDataAndType(uri, "application/x-mpegURL");

        try {
            startActivity(generic);
        } catch (ActivityNotFoundException e) {
            showError(
                    "No encontre un reproductor externo.\n"
                            + "Instala VLC en el Fire TV y vuelve a intentar."
            );
        }
    }

    private void stopCurrent() {
        generation++;
        handler.removeCallbacks(tune);
        handler.removeCallbacks(watchPlayback);
        pendingTune = false;
        videoStarted = false;
        if (player == null) return;
        player.setVolume(0f);
        if (listener != null) player.removeListener(listener);
        listener = null;
        if (frameClock != null) player.clearVideoFrameMetadataListener(frameClock);
        frameClock = null;
        player.pause();
        player.stop();
        player.clearMediaItems();
    }

    @Override
    protected void onPause() {
        resumePlayback = pendingTune || listener != null;
        stopCurrent();
        super.onPause();
    }

    private void releasePlayer() {
        if (player == null) return;
        playerView.setPlayer(null);
        player.release();
        player = null;
    }

    @Override
    protected void onStop() {
        releasePlayer();
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        releasePlayer();
        super.onDestroy();
    }
}
