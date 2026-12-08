package com.example.shop.support;

import com.example.fw.core.FwResult;

/** B-entangled: own bean with a ref to an old-framework bean (okResult). */
public class FwAwareReporter {
    private FwResult<String> result;

    public void setResult(FwResult<String> result) { this.result = result; }

    public String status() {
        return result.isOk() ? "UP:" + result.getData() : "DOWN";
    }
}
