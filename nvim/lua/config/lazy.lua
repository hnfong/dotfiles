-- Bootstrap lazy.nvim
local lazypath = vim.fn.stdpath("data") .. "/lazy/lazy.nvim"
if not (vim.uv or vim.loop).fs_stat(lazypath) then
  local lazyrepo = "https://github.com/folke/lazy.nvim.git"
  local out = vim.fn.system({ "git", "clone", "--filter=blob:none", "--branch=stable", lazyrepo, lazypath })
  if vim.v.shell_error ~= 0 then
    vim.api.nvim_echo({
      { "Failed to clone lazy.nvim:\n", "ErrorMsg" },
      { out, "WarningMsg" },
      { "\nPress any key to exit..." },
    }, true, {})
    vim.fn.getchar()
    os.exit(1)
  end
end
vim.opt.rtp:prepend(lazypath)

-- Make sure to setup `mapleader` and `maplocalleader` before
-- loading lazy.nvim so that mappings are correct.
-- This is also a good place to setup other settings (vim.opt)
vim.g.mapleader = "\\"
vim.g.maplocalleader = "\\"

LspConfigs = function()

    -- Much of this is currently referencing https://www.swift.org/documentation/articles/zero-to-swift-nvim.html#language-server-support
    vim.lsp.config('sourcekit', {
        capabilities = {
            workspace = {
                didChangeWatchedFiles = {
                    dynamicRegistration = true,
                },
            },
        },
    })
    vim.lsp.enable('sourcekit')

    -- Python LSP (Pyright)
    vim.lsp.config('pyright', {
        capabilities = require('cmp_nvim_lsp').default_capabilities(vim.lsp.protocol.make_client_capabilities()),
        settings = {
            python = {
                analysis = {
                    -- autoSearchPaths = true,
                    -- useLibraryCodeForTypes = true,
                    -- diagnosticMode = "openFilesOnly",
                    -- typeCheckingMode = "basic",  -- "off", "basic", or "strict"
                    ignore = { '*' }, -- Ignore all files for analysis to exclusively use Ruff for linting
                },
            },
        },
    })
    -- vim.lsp.enable('pyright')


    vim.lsp.config("ts_ls", {
        on_attach = on_attach,
        flags = lsp_flags,
        settings = {
            completions = {
                completeFunctionCalls = true
            }
        }
    })
    vim.lsp.enable("ts_ls")

    vim.lsp.config("rust_analyzer", {
        on_attach = on_attach,
        settings = {
            ["rust-analyzer"] = {
                imports = {
                    granularity = {
                        group = "module",
                    },
                    prefix = "self",
                },
                cargo = {
                    buildScripts = {
                        enable = true,
                    },
                },
                procMacro = {
                    enable = true
                },
            }
        }
    })
    vim.lsp.enable("rust_analyzer")

    vim.lsp.enable("clangd")
    -- vim.lsp.enable("ruff")
    -- vim.lsp.enable('htmx')
    vim.lsp.enable('bashls')
    vim.lsp.enable('ty')

    -- Maybe look at these as well --
    -- https://github.com/blopker/codebook An unholy spell checker for code.
    -- https://www.npmjs.com/package/@github/copilot-language-server
    -- https://github.com/georgewfraser/java-language-server
    -- https://projects.eclipse.org/projects/eclipse.jdt.ls
    -- https://github.com/SilasMarvin/lsp-ai - LSP-AI is an open source language server that serves as a backend for AI-powered functionality in your favorite code
    -- https://github.com/ltex-plus/ltex-ls-plus - LaTeX
    -- https://github.com/luals/lua-language-server - Main difficulty is the language server needs some installation (homebrew...)
    -- perl...
    -- ruby https://shopify.github.io/ruby-lsp/
    -- https://github.com/hangyav/textLSP - AI based also
    -- https://github.com/astral-sh/ty -------------------------- !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!1 Rust based python checker and language server

    vim.api.nvim_create_autocmd('LspAttach', {
        desc = 'LSP Actions',
        callback = function(args)
            vim.keymap.set('n', '<F1>', vim.lsp.buf.hover, {noremap = true, silent = true})
            vim.keymap.set('n', '<F7>', function()
                if vim.diagnostic.is_enabled() then
                    vim.diagnostic.enable(false)
                    print("Disabled vim.diagnostic")
                else
                    vim.diagnostic.enable(true)
                    print("Enabled vim.diagnostic")
                end
            end, {noremap = true, silent = true})
            vim.keymap.set('n', 'gd', vim.lsp.buf.definition, {noremap = true, silent = true})

            vim.keymap.set('n', '<End>', function()
                vim.diagnostic.goto_next()
                vim.diagnostic.open_float(nil, { focus = false })
            end, { desc = "Next diagnostic and show message" })

            vim.keymap.set('n', '<CR>', function()
                vim.diagnostic.open_float(nil, { focus = false })
                vim.cmd('nohl')
            end, { desc = "Show diagnostic message" })

            -- Basically avoid the "syntax-rehighlighting" -- I have no idea why they just shove this feature down our throats...
            -- https://www.reddit.com/r/neovim/comments/zjqquc/how_do_i_turn_off_semantic_tokens/
            local client = vim.lsp.get_client_by_id(args.data.client_id)
            client.server_capabilities.semanticTokensProvider = nil
        end,
    })

end

-- Setup lazy.nvim
require("lazy").setup({
  spec = {
    { 'nvim-telescope/telescope.nvim', tag = 'v0.2.2', dependencies = { 'nvim-lua/plenary.nvim' } },
    { 'nvim-tree/nvim-tree.lua' },
    -- { 'github/copilot.vim' },
    { 'nvim-treesitter/nvim-treesitter', branch = 'main' },
    {
        "neovim/nvim-lspconfig",
        config = function()
            -- vim.diagnostic.enable(false)
            LspConfigs()
        end,
    },

    -- {
        -- "leonardcser/cursortab.nvim",
        -- -- version = "*",  -- Use latest tagged version for more stability
        -- build = "cd server && go build",
        -- config = function()
            -- require("cursortab").setup()
        -- end,
    -- },


    -- Much of this is currently referencing https://www.swift.org/documentation/articles/zero-to-swift-nvim.html#language-server-support
    {
        "hrsh7th/nvim-cmp",
        version = false,
        event = "InsertEnter",
        dependencies = {
            "hrsh7th/cmp-nvim-lsp",
            "hrsh7th/cmp-path",
            "hrsh7th/cmp-buffer",
        },
        config = function()
            local cmp = require('cmp')

            cmp.setup({
                -- ✋ Don't trigger automatically (we'll control it manually)
                completion = { autocomplete = false },

                sources = cmp.config.sources({
                    { name = "nvim_lsp" },
                    { name = "buffer" },
                    { name = "path" },
                }),

                mapping = cmp.mapping.preset.insert({
                    -- ↩️ Accept current selection
                    ["<CR>"] = cmp.mapping.confirm({ select = true }),

                    -- ⇥ / ⇧⇥ navigate items if menu is visible
                    ["<Tab>"] = cmp.mapping(function(fallback)
                        if cmp.visible() then
                            cmp.select_next_item()
                        else
                            fallback()
                        end
                    end, { "i", "s" }),
                    ["<S-Tab>"] = cmp.mapping(function(fallback)
                        if cmp.visible() then
                            cmp.select_prev_item()
                        else
                            fallback()
                        end
                    end, { "i", "s" }),

                    -- 🧠 Manual triggers
                    ["<C-n>"] = cmp.mapping(function()
                        cmp.complete()
                        if cmp.visible() then
                            cmp.select_next_item()
                        end
                    end, { "i" }),

                    -- This overwrites copilot, but let's accept it for now.
                    ["<RIGHT>"] = cmp.mapping(function()
                        cmp.complete()
                    end, { "i" }),

                    -- Revert to default
                    ["<C-p>"] = function()
                        -- Let Vim handle its default insert-mode completion
                        vim.api.nvim_feedkeys(vim.api.nvim_replace_termcodes("<C-p>", true, false, true), "n", false)
                    end,

                }),
            })

            -- ⚡ Automatically trigger completion when typing "."
            -- vim.api.nvim_create_autocmd("TextChangedI", {
                -- pattern = "*",
                -- callback = function()
                    -- local line = vim.fn.getline('.')
                    -- local col = vim.fn.col('.') - 1
                    -- if col > 0 and line:sub(col, col) == '.' then
                        -- cmp.complete()
                    -- end
                -- end,
            -- })
        end,
    },


    { 'junegunn/vim-peekaboo' }, -- Peekaboo will show you the contents of the registers on the sidebar when you hit " or @ in normal mode or <CTRL-R> in insert mode.
    { "cbochs/portal.nvim" }, -- Portal is a plugin that aims to build upon and enhance existing location lists (e.g. jumplist, changelist, quickfix list, etc.)
    { 'chrishrb/gx.nvim', submodules = false, config = true, keys = { { "gx", "<cmd>Browse<cr>", mode = { "n", "x" } } }, cmd = { "Browse" }, init = function ()
      vim.g.netrw_nogx = 1 -- disable netrw gx
    end },

    {
        -- https://github.com/iamcco/markdown-preview.nvim/issues/690#issuecomment-2371742039
        -- install markdown-preview.nvim without yarn or npm
        'iamcco/markdown-preview.nvim',
        event = "VeryLazy",
        cmd = { 'MarkdownPreviewToggle', 'MarkdownPreview', 'MarkdownPreviewStop' },
        ft = { 'markdown' },
        -- Uncomment this for build.
        -- build = function()
            -- vim.fn['mkdp#util#install']()
        -- end,
    },

    -- These are probably great but I don't have time to train myself to use them
    -- https://github.com/tpope/vim-surround  - shorter keystrokes for surrounding quotes, parenthesis, etc.
    --
    -- Might be slow
    -- { 'wellle/context.vim' },  -- A Vim plugin that shows the context of the currently visible buffer contents
  },
  -- Configure any other settings here. See the documentation for more details.
  -- colorscheme that will be used when installing plugins.
  -- install = { colorscheme = { "habamax" } },
  -- automatically check for plugin updates
  checker = { enabled = false },
})

local _cursorTabEnabled = false

ToggleCursorTab = function()
  if _cursorTabEnabled then
    require("cursortab").setup({
      enabled = false,
    })
  else
    print "Enabling. Llama.cpp command: ~/projects/llama.gguf/llama-server -m ~/Downloads/sweep-next-edit-1.5b.q8_0.v2.gguf --port 7000"
    require("cursortab").setup({
      enabled = true,
      log_level = "debug",  -- "trace", "debug", "info", "warn", "error"
      state_dir = vim.fn.stdpath("state") .. "/cursortab",  -- Directory for runtime files (log, socket, pid)

      keymaps = {
        accept = "<Tab>",           -- Keymap to accept completion, or false to disable
        partial_accept = "<S-Tab>", -- Keymap to partially accept, or false to disable
        trigger = "<S-RIGHT>",      -- Keymap to manually trigger completion, or false to disable
      },

      ui = {
        colors = {
          deletion = "#4f2f2f",      -- Background color for deletions
          addition = "#394f2f",      -- Background color for additions
          modification = "#282e38",  -- Background color for modifications
          completion = "#80899c",    -- Foreground color for completions
        },
        jump = {
          symbol = "",              -- Symbol shown for jump points
          text = " TAB ",            -- Text displayed after jump symbol
          show_distance = true,      -- Show line distance for off-screen jumps
          bg_color = "#373b45",      -- Jump text background color
          fg_color = "#bac1d1",      -- Jump text foreground color
        },
      },

      behavior = {
        idle_completion_delay = 50,  -- Delay in ms after idle to trigger completion (-1 to disable)
        text_change_debounce = 50,   -- Debounce in ms after text change to trigger completion (-1 to disable)
        max_visible_lines = 12,      -- Max visible lines per completion (0 to disable)
        cursor_prediction = {
          enabled = true,            -- Show jump indicators after completions
          auto_advance = true,       -- When no changes, show cursor jump to last line
          proximity_threshold = 2,   -- Min lines apart to show cursor jump (0 to disable)
        },
      },

      provider = {
        type = "sweep",                      -- Provider: "inline", "fim", "sweep", "sweepapi", "zeta", "copilot", or "mercuryapi"
        url = "http://127.0.0.1:7000",        -- URL of the provider server
        api_key_env = "",                     -- Env var name for API key (e.g., "OPENAI_API_KEY")
        model = "",                           -- Model name
        temperature = 0.0,                    -- Sampling temperature
        max_tokens = 512,                     -- Max tokens to generate
        top_k = 50,                           -- Top-k sampling
        completion_timeout = 5000,            -- Timeout in ms for completion requests
        max_diff_history_tokens = 512,        -- Max tokens for diff history (0 = no limit)
        completion_path = "/v1/completions",  -- API endpoint path
        fim_tokens = {                        -- FIM tokens (for FIM provider)
          prefix = "<|fim_prefix|>",
          suffix = "<|fim_suffix|>",
          middle = "<|fim_middle|>",
        },
        privacy_mode = true,                  -- Don't send telemetry to provider
      },

      blink = {
        enabled = false,    -- Enable blink source
        ghost_text = true,  -- Show native ghost text alongside blink menu
      },

      debug = {
        immediate_shutdown = false,  -- Shutdown daemon immediately when no clients
      },
    })
  end
end
