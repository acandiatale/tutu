package com.example.desk.support;

import com.example.fw.core.FwStrings;

/** Uses the framework and holds an address with a password inside: the port step never sends it to the LLM. */
public class FileDropClient {
    private static final String DROP = "ftp://deskuser:not-a-real-secret@files.example.invalid/in";

    public String target(String name) {
        return DROP + "/" + FwStrings.defaultIfBlank(name, "drop.txt");
    }
}
