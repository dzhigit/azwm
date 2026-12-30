-- LEGACY ARITHMETIC SIMULATOR ONLY — DO NOT APPROVE OR ACTIVATE.
-- This draft uses input.event and input.state and is intentionally NOT the
-- address-first, chain-only ZeroChain contract implementation.
-- Its FileStateStore-backed tests preserve the agreed payout arithmetic:
-- Mint 150 units = 15 referrer + up to 135 matrix + system remainder;
-- existing queue is serviced FIFO before a new participant is appended.
-- Production migration must derive all progress from confirmed ZeroChain
-- transactions supplied in input.contract_context. Do not copy this script's
-- input.state model into production. Mint identity/referrer encoding and
-- exact PAYOUT transaction shape still require real confirmed TX samples.

local LEVELS = {
    { amount = 5, required = 1 },
    { amount = 10, required = 3 },
    { amount = 15, required = 9 },
    { amount = 35, required = 27 }
}

local function is_integer(value)
    return type(value) == "number" and math.type(value) == "integer"
end

local function copy_queue(queue)
    if queue == nil then
        return {}
    end
    if type(queue) ~= "table" then
        return nil
    end

    local count = 0
    local maximum = 0
    for key, _ in pairs(queue) do
        if not is_integer(key) or key < 1 then
            return nil
        end
        count = count + 1
        if key > maximum then
            maximum = key
        end
    end
    -- Reject sparse arrays rather than silently dropping entries via ipairs.
    if count ~= maximum then
        return nil
    end

    local result = {}
    for i = 1, count do
        local item = queue[i]
        if type(item) ~= "table" or item.completed ~= nil then
            return nil
        end
        result[i] = {
            address = item.address,
            level = item.level,
            paid = item.paid
        }
    end
    return result
end

function execute(input)
    local event = input.event or {}
    local state = input.state or {}
    local participant = event.participant
    local referrer = event.referrer
    local mint_number = (state.mint_number or 0) + 1

    if type(participant) ~= "string" or participant:match("%S") == nil
        or #participant > 256 then
        return { accepted = false }
    end
    if type(referrer) ~= "string" or referrer:match("%S") == nil
        or #referrer > 256 then
        return { accepted = false }
    end
    -- This policy is defined for exactly one 150-unit Mint per event.
    if not is_integer(event.amount_units) or event.amount_units ~= 150 then
        return { accepted = false }
    end
    if not is_integer(mint_number) or mint_number < 1 then
        return { accepted = false }
    end

    local queue = copy_queue(state.matrix_queue)
    if queue == nil then
        return { accepted = false }
    end
    local completed_source = state.completed_addresses
    if completed_source == nil then
        completed_source = {}
    end
    if type(completed_source) ~= "table" then
        return { accepted = false }
    end
    local completed_addresses = {}
    for address, completed in pairs(completed_source) do
        if type(address) ~= "string" or address:match("%S") == nil
            or #address > 256 or completed ~= true then
            return { accepted = false }
        end
        completed_addresses[address] = true
    end

    -- Validate the entire persisted queue before paying anyone. Invalid
    -- progress or a completed address still in the queue must never be paid.
    local seen_addresses = {}
    for _, member in ipairs(queue) do
        if type(member.address) ~= "string" or member.address:match("%S") == nil
            or #member.address > 256 then
            return { accepted = false }
        end
        if seen_addresses[member.address] or completed_addresses[member.address] then
            return { accepted = false }
        end
        local level = member.level
        local paid = member.paid
        if not is_integer(level) or level < 1 or level > #LEVELS then
            return { accepted = false }
        end
        if not is_integer(paid) or paid < 0 or paid >= LEVELS[level].required then
            return { accepted = false }
        end
        seen_addresses[member.address] = true
    end

    local allocations = {
        { recipient = referrer, asset = "ZER", amount_units = 15 }
    }
    local matrix_paid = 0
    local processed = {}

    -- At most four existing queue positions are serviced per Mint.
    local slots = math.min(#queue, 4)
    for i = 1, slots do
        local member = queue[i]
        local level = member.level
        local paid = member.paid
        local paid_level = level
        local rule = LEVELS[level]

        -- Preserve FIFO and the 135-unit matrix budget. If the next
        -- participant cannot be paid in full, stop; do not skip ahead.
        if matrix_paid + rule.amount > 135 then
            break
        end
        table.insert(allocations, {
            recipient = member.address,
            asset = "ZER",
            amount_units = rule.amount
        })
        matrix_paid = matrix_paid + rule.amount
        paid = paid + 1
        if paid >= rule.required and level < 4 then
            level = level + 1
            paid = 0
        end
        member.level = level
        member.paid = paid
        if level == 4 and paid >= LEVELS[4].required then
            completed_addresses[member.address] = true
            member.completed = true
        end
        table.insert(processed, {
            address = member.address,
            level_paid = paid_level,
            amount_units = rule.amount,
            progress = paid,
            next_level = level
        })
    end

    if matrix_paid > 135 then
        return { accepted = false }
    end

    -- Fully paid participants are permanently retired from the matrix.
    local active_queue = {}
    for _, member in ipairs(queue) do
        if not member.completed then
            table.insert(active_queue, member)
        end
    end
    queue = active_queue

    -- Existing addresses keep their FIFO position; completed addresses
    -- can never re-enter the queue.
    if not seen_addresses[participant] and not completed_addresses[participant] then
        table.insert(queue, { address = participant, level = 1, paid = 0 })
    end

    local system_retained = 135 - matrix_paid
    local cumulative_system = (state.system_retained or 0) + system_retained
    local cumulative_minted = (state.total_minted or 0) + 150
    local cumulative_referrer = (state.total_referrer or 0) + 15
    local cumulative_matrix = (state.total_matrix_paid or 0) + matrix_paid

    return {
        accepted = true,
        allocations = allocations,
        state_updates = {
            mint_number = mint_number,
            matrix_queue = queue,
            completed_addresses = completed_addresses,
            system_retained = cumulative_system,
            total_minted = cumulative_minted,
            total_referrer = cumulative_referrer,
            total_matrix_paid = cumulative_matrix,
            last_mint = {
                mint_number = mint_number,
                participant = participant,
                referrer = referrer,
                matrix_paid = matrix_paid,
                system_retained = system_retained,
                processed = processed
            }
        }
    }
end
