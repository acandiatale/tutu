package com.example.notes.core;

import java.nio.charset.StandardCharsets;
import org.apache.commons.codec.binary.Base58;
import org.springframework.stereotype.Component;

/** Short, URL-safe note ids: Base58 of the note key (commons-codec 1.23.0 and later). */
@Component
public class NoteIds {

    private final Base58 base58 = new Base58();

    public String idOf(String key) {
        return base58.encodeToString(key.getBytes(StandardCharsets.UTF_8));
    }

    public String keyOf(String id) {
        return new String(base58.decode(id), StandardCharsets.UTF_8);
    }
}
