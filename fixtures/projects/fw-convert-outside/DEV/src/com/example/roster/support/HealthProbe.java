package com.example.roster.support;

import com.example.fw.core.FwResult;

/** Returns the framework's result envelope: left by the carry, rewritten by the port step. Bean healthProbe: name. */
public class HealthProbe {
    private String name = "roster";

    public void setName(String name) {
        this.name = name;
    }

    public FwResult<String> probe(boolean up) {
        return up ? FwResult.ok(name) : FwResult.fail("DOWN");
    }

    public String line(boolean up) {
        FwResult<String> result = probe(up);
        return result.isOk() ? "UP " + result.getData() : result.getCode() + " " + name;
    }
}
