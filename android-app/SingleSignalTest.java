package com.aletv.app;

import java.util.List;

public class SingleSignalTest {
    public static void main(String[] args) {
        List<Channel> rows = PlaylistParser.parse(
                "#EXTM3U\n#EXTINF:-1 tvg-id=\"CanalN.pe@SD\",Canal N\n"
                + "#ALETV-ALT-URL:https://example.org/old\n"
                + "#ALETV-AUDIO:mp2\nhttps://example.org/live\n"
                + "#EXTINF:-1 tvg-id=\"ATVPlus.pe@SD\",ATV+\n"
                + "#EXTVLCOPT:http-referrer=https://example.org/\nhttps://example.org/atvplus\n");
        if (rows.size() != 2 || !rows.get(0).audioCodec.equals("mp2")
                || !rows.get(0).url.equals("https://example.org/live")
                || !rows.get(1).audioCodec.isEmpty()
                || !rows.get(1).referer.equals("https://example.org/")) {
            throw new AssertionError("Se mezclaron datos de distintas señales");
        }
    }
}
