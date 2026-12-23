package com.example.desk.imports;

import org.apache.commons.cli.CommandLine;
import org.apache.commons.cli.GnuParser;
import org.apache.commons.cli.Options;
import org.apache.commons.cli.ParseException;

/** The options of an import, written like a command line (commons-cli: declared `provided`, a file in WEB-INF/lib). */
public class ImportOptions {

    private final CommandLine line;

    public ImportOptions(String text) throws ParseException {
        Options options = new Options();
        options.addOption("d", true, "the desk the rows belong to");
        this.line = new GnuParser().parse(options, text.trim().split("\\s+"));
    }

    public String desk() {
        return line.getOptionValue("d", "main");
    }
}
