package com.example.fw.service;

import java.util.List;

/** Reads the service definitions the service manager runs. */
public interface FwServiceLoader {

    /** Where the definitions come from: {@code xml} or {@code db}. */
    String getSource();

    /** Loads the definitions and returns their names (file names or row keys). */
    List<String> load();
}
