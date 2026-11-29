package com.example.fw.query;

import java.util.List;

/** Reads the framework's SQL files. */
public interface FwQueryLoader {

    List<String> load();
}
