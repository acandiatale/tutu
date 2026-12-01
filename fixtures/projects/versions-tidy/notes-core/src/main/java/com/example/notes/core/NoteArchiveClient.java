package com.example.notes.core;

import java.time.Duration;
import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestTemplate;

/** Sends a note to the archive service under its short id. */
@Component
public class NoteArchiveClient {

    private final RestTemplate rest;
    private final NoteIds ids;

    public NoteArchiveClient(RestTemplateBuilder builder, NoteIds ids) {
        this.rest = builder.rootUri("http://archive.example.com").setConnectTimeout(Duration.ofSeconds(2)).build();
        this.ids = ids;
    }

    public String archive(String key, String text) {
        return rest.postForObject("/notes/{id}", text, String.class, ids.idOf(key));
    }
}
