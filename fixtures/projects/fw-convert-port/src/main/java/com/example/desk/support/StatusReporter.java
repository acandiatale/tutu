package com.example.desk.support;

import com.example.fw.core.FwResult;

/** Returns the framework's result envelope. Bean statusReporter: one constructor argument. */
public class StatusReporter {
    private final String component;

    public StatusReporter(String component) {
        this.component = component;
    }

    public FwResult<String> check(boolean up) {
        return up ? FwResult.ok(component) : FwResult.fail("DOWN");
    }

    public String line(boolean up) {
        FwResult<String> result = check(up);
        return result.isOk() ? "UP " + result.getData() : result.getCode() + " " + component;
    }
}
