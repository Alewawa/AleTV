package com.aletv.app;

import android.content.Context;
import android.content.Intent;
import android.os.SystemClock;
import android.view.KeyEvent;

import androidx.lifecycle.Lifecycle;
import androidx.media3.common.Player;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.ui.PlayerView;
import androidx.test.core.app.ActivityScenario;
import androidx.test.core.app.ApplicationProvider;
import androidx.test.ext.junit.runners.AndroidJUnit4;

import org.junit.Test;
import org.junit.runner.RunWith;
import java.util.ArrayList;
import java.util.concurrent.atomic.AtomicBoolean;

import static org.junit.Assert.*;

@RunWith(AndroidJUnit4.class)
public final class ChannelSwitchTest {
    private static ExoPlayer player(PlayerActivity activity) {
        return (ExoPlayer) ((PlayerView) activity.findViewById(R.id.playerView)).getPlayer();
    }

    private static void waitForMedia(ActivityScenario<PlayerActivity> scenario, String id) {
        long deadline = SystemClock.elapsedRealtime() + 18000;
        AtomicBoolean running = new AtomicBoolean();
        while (SystemClock.elapsedRealtime() < deadline) {
            scenario.onActivity(activity -> {
                ExoPlayer p = player(activity);
                if (p == null || p.getCurrentMediaItem() == null) return;
                if (!p.getCurrentMediaItem().mediaId.startsWith(id + "-")) return;
                if (p.getVideoDecoderCounters() == null || p.getAudioDecoderCounters() == null) return;
                running.set(p.isPlaying() && p.getVolume() > 0f
                        && p.getVideoDecoderCounters().renderedOutputBufferCount > 5
                        && p.getAudioDecoderCounters().renderedOutputBufferCount > 5
                        && p.getCurrentPosition() > 650);
            });
            if (running.get()) return;
            SystemClock.sleep(100);
        }
        fail("No se confirmó video y audio para " + id);
    }

    private static void change(PlayerActivity activity) {
        ExoPlayer before = player(activity);
        activity.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_DPAD_UP));
        assertEquals(0f, before.getVolume(), 0f);
        assertFalse(before.getPlayWhenReady());
        assertEquals(0, before.getMediaItemCount());
        assertSame(before, player(activity));
    }

    @Test
    public void mp2AndAacSwitchWithoutOverlap() {
        Context context = ApplicationProvider.getApplicationContext();
        ArrayList<Channel> channels = new ArrayList<>();
        for (String id : new String[]{"L1", "L1Max", "MovistarDeportes", "AAC"}) {
            String codec = id.equals("AAC") ? "aac" : "mp2";
            channels.add(new Channel(id, id, "Test",
                    "asset:///samples/" + codec + "/stream.m3u8", "", codec, "", "", ""));
        }
        Intent intent = new Intent(context, PlayerActivity.class);
        intent.putExtra("channels", channels);
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        try (ActivityScenario<PlayerActivity> scenario = ActivityScenario.launch(intent)) {
            waitForMedia(scenario, "L1");
            for (String id : new String[]{"L1Max", "MovistarDeportes", "AAC", "L1"}) {
                scenario.onActivity(ChannelSwitchTest::change);
                waitForMedia(scenario, id);
            }
            scenario.onActivity(activity -> {
                for (int i = 0; i < 10; i++) change(activity);
            });
            waitForMedia(scenario, "MovistarDeportes");
            scenario.moveToState(Lifecycle.State.CREATED);
            scenario.moveToState(Lifecycle.State.RESUMED);
            waitForMedia(scenario, "MovistarDeportes");
        }
    }
}
