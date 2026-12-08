package com.example.shop.support;

import com.example.fw.core.FwResult;
import com.example.fw.core.FwStrings;

/** C5: uses classes of the OLD framework line (FwStrings, FwResult). XML bean maskingService. */
public class MaskingService {
    private int keep = 2;

    public void setKeep(int keep) {
        this.keep = keep;
    }

    public FwResult<String> mask(String s) {
        if (FwStrings.isBlank(s)) {
            return FwResult.fail("BLANK");
        }
        return FwResult.ok(FwStrings.mask(s, keep));
    }
}
