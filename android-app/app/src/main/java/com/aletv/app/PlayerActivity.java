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
import org.videolan.libvlc.LibVLC;
import org.videolan.libvlc.Media;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import androidx.media3.exoplayer.DefaultLoadControl;
import org.videolan.libvlc.MediaPlayer;
import org.videolan.libvlc.util.VLCVideoLayout;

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

    private VLCVideoLayout vlcView;
    private LibVLC vlc;
    private MediaPlayer vlcPlayer;
    private boolean alternateEngine;
    private boolean resumePlayback;
    private boolean videoStarted;
    private long lastPosition;
    private long lastProgress;
    private long vlcTime;
    private boolean pendingTune;
    private boolean saved;
    private final ExecutorService cleanup = Executors.newSingleThreadExecutor();
    private Player.Listener listener;
    private final Runnable tune = () -> {
        pendingTune = false;
        startPlayback();
    };
    private static final long TIMEOUT_MS = 12000;
    private final Runnable watchPlayback = this::checkPlayback;
    private String activeUrl = "";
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
        vlcView = findViewById(R.id.vlcView);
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
            alternateEngine = false;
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

        int size = channels.size();
        currentIndex = (currentIndex + delta + size) % size;

        alternateEngine = false;
        errorPanel.setVisibility(View.GONE);
        // Actualizar el nombre de inmediato. Si llegan más pulsaciones,
        // abrir únicamente el último canal elegido.
        currentChannel = channels.get(currentIndex);
        updateChannelOverlay();
        pendingTune = true;
        handler.removeCallbacks(tune);
        handler.removeCallbacks(watchPlayback);
        handler.postDelayed(tune, 220);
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

    private boolean preferVlc() {
        // La lista informa el códec detectado. Con una lista antigua se conserva
        // el tratamiento especial de los canales que suelen utilizar MP2.
        String codec = currentChannel.audioCodec;
        if (!codec.isEmpty()) return codec.equals("mp2") || codec.equals("mp1");
        String id = currentChannel.id.split("@", 2)[0].toLowerCase(java.util.Locale.ROOT);
        return id.equals("canaln.pe") || id.equals("l1.pe") || id.equals("l1max.pe")
                || id.equals("movistardeportes.pe");
    }

    private void failPlayback() {
        if (pendingTune || isFinishing() || isDestroyed()) return;
        if (!alternateEngine) {
            // Un solo intento con el otro decodificador, siempre con la misma URL.
            alternateEngine = true;
            startPlayback();
        } else {
            releasePlayer();
            showError("No se pudo reproducir " + currentChannel.name
                    + ".\nPulsa ↑ o ↓ para cambiar de canal.");
        }
    }

    private void checkPlayback() {
        if (pendingTune || (vlcPlayer == null && player == null)) return;
        long now = android.os.SystemClock.elapsedRealtime();
        // VLC comunica su reloj mediante eventos. Evitar consultas JNI síncronas.
        long position = vlcPlayer != null ? vlcTime : player.getCurrentPosition();
        boolean audio = vlcPlayer != null || player.getCurrentTracks().isTypeSelected(C.TRACK_TYPE_AUDIO);
        boolean paused = vlcPlayer == null && !player.getPlayWhenReady();
        if (paused) {
            lastProgress = now;
        } else if (videoStarted && audio && position > 0 && position != lastPosition) {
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
        handler.postDelayed(watchPlayback, 1000);
    }

    private void startVlc() {
        if (vlc == null) vlc = new LibVLC(getApplicationContext());
        MediaPlayer playing = new MediaPlayer(vlc);
        vlcPlayer = playing;
        playing.attachViews(vlcView, null, false, false);
        playing.setEventListener(event -> {
            if (vlcPlayer != playing || pendingTune) return;
            if (event.type == MediaPlayer.Event.Vout && event.getVoutCount() > 0) {
                videoStarted = true;
            } else if (event.type == MediaPlayer.Event.TimeChanged) {
                vlcTime = event.getTimeChanged();
            } else if (event.type == MediaPlayer.Event.EncounteredError
                    || event.type == MediaPlayer.Event.EndReached) {
                handler.post(() -> { if (vlcPlayer == playing) failPlayback(); });
            }
        });
        Media media = new Media(vlc, Uri.parse(activeUrl));
        try {
            media.setHWDecoderEnabled(true, false);
            media.addOption(":network-caching=1800");
            if (!currentChannel.userAgent.isEmpty()) {
                media.addOption(":http-user-agent=" + currentChannel.userAgent);
            }
            if (!currentChannel.referer.isEmpty()) {
                media.addOption(":http-referrer=" + currentChannel.referer);
            }
            playing.setMedia(media);
        } finally {
            media.release();
        }
        playing.play();
    }

    private void startPlayback() {
        if (currentChannel == null) return;
        boolean useVlc = preferVlc() != alternateEngine;
        stopCurrent(useVlc);
        activeUrl = currentChannel.url;
        if (activeUrl.isEmpty()) {
            showError("Este canal no tiene una URL valida.");
            return;
        }

        playerView.setVisibility(useVlc ? View.GONE : View.VISIBLE);
        vlcView.setVisibility(useVlc ? View.VISIBLE : View.GONE);
        videoStarted = false;
        lastPosition = -1;
        vlcTime = 0;
        saved = false;
        lastProgress = android.os.SystemClock.elapsedRealtime();
        handler.postDelayed(watchPlayback, 1000);
        if (useVlc) {
            try {
                startVlc();
            } catch (RuntimeException | LinkageError error) {
                failPlayback();
            }
            return;
        }

        DefaultHttpDataSource.Factory httpFactory =
                new DefaultHttpDataSource.Factory()
                        .setAllowCrossProtocolRedirects(true)
                        .setConnectTimeoutMs(6500)
                        .setReadTimeoutMs(9500)
                        .setUserAgent(
                                currentChannel.userAgent.isEmpty()
                                        ? "Mozilla/5.0 (Android TV; AleTV/1.6)"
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
            player = new ExoPlayer.Builder(this,
                    new DefaultRenderersFactory(this).setEnableDecoderFallback(true))
                    .setLoadControl(new DefaultLoadControl.Builder()
                            .setBufferDurationsMs(5000, 16000, 1000, 2000)
                            .setTargetBufferBytes(16 * 1024 * 1024)
                            .build())
                    .setReleaseTimeoutMs(600)
                    .build();
            playerView.setPlayer(player);
        }
        listener = new Player.Listener() {
            @Override
            public void onRenderedFirstFrame() {
                if (listener == this && !pendingTune) videoStarted = true;
            }

            @Override
            public void onPlaybackStateChanged(int state) {
                if (state == Player.STATE_ENDED) {
                    handler.post(() -> { if (listener == this && !pendingTune) failPlayback(); });
                }
            }

            @Override
            public void onPlayerError(PlaybackException error) {
                handler.post(() -> { if (listener == this && !pendingTune) failPlayback(); });
            }
        };
        player.addListener(listener);
        player.setMediaSource(mediaSourceFactory.createMediaSource(MediaItem.fromUri(activeUrl)));
        player.prepare();
        player.setPlayWhenReady(true);
    }

    private void showError(String message) {
        errorText.setText(message);
        errorPanel.setVisibility(View.VISIBLE);
        Button retry = findViewById(R.id.playerRetryButton);
        retry.requestFocus();
    }

    private void openExternalPlayer() {
        if (currentChannel == null || currentChannel.url.isEmpty()) return;

        Uri uri = Uri.parse(activeUrl.isEmpty() ? currentChannel.url : activeUrl);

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

    private void releasePlayer() {
        handler.removeCallbacks(tune);
        pendingTune = false;
        stopCurrent(true);
    }

    private void stopCurrent(boolean releaseExo) {
        handler.removeCallbacks(watchPlayback);
        if (vlcPlayer != null) {
            MediaPlayer previous = vlcPlayer;
            vlcPlayer = null;
            previous.setEventListener(null);
            previous.detachViews();
            // Desvincular la vista en el hilo principal y cerrar la red fuera de él.
            cleanup.execute(() -> {
                try {
                    previous.stop();
                } finally {
                    previous.release();
                }
            });
        }
        if (player != null) {
            if (listener != null) player.removeListener(listener);
            listener = null;
            if (releaseExo) {
                playerView.setPlayer(null);
                player.release();
                player = null;
            } else {
                player.stop();
                player.clearMediaItems();
            }
        }
    }

    @Override
    protected void onStop() {
        super.onStop();
        resumePlayback = pendingTune || player != null || vlcPlayer != null;
        releasePlayer();
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        releasePlayer();
        if (vlc != null) {
            cleanup.execute(vlc::release);
            vlc = null;
        }
        cleanup.shutdown();
        super.onDestroy();
    }
}
